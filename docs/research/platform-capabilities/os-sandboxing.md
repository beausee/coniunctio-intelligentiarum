# OS-level sandboxing — what can actually confine a tool, per platform

Last verified: 2026-08-06
Freshness-window: 90 days
<!-- OS capabilities tier. Load-bearing for the containment design note's layer 5 and for the owner's portability rule (build
for the Mac now, adapt on Windows later, but keep the seam obvious). Live-researched 2026-07-23. -->

## The headline

**No single primitive confines equally across macOS, Windows and Linux — and not merely because the
APIs differ, but because their EXPRESSIVE POWER differs.** Any honest cross-platform layer is a
dispatcher over three different designs. **Nobody got portability free:** every 2026 implementation
either wrote three backends (Codex, Anthropic's `sandbox-runtime`, Microsoft's MXC) or retreated to
containers/VMs (OpenHands, Open Interpreter, cua).

| | Filesystem → a folder | Network → specific hosts |
|---|---|---|
| **macOS** Seatbelt (`sandbox-exec`) | ✅ path/glob policy | ✅ deny all except loopback |
| **Linux** Landlock | ✅ its strength | ❌ **TCP port numbers only — cannot name a host.** Worthless as an allowlist |
| **Linux** bubblewrap + seccomp | ✅ bind-mount allowlist | ✅ **strongest** — remove the network namespace entirely, relay egress over a Unix socket. No IP stack to bypass |
| **Windows** | ❌ **no path-policy primitive exists** — you confine by *identity*: a dedicated user + ACLs + restricted tokens with synthetic SIDs | ✅ WFP filter scoped to the sandbox SID |

## Per-platform detail

**macOS — `sandbox-exec` is deprecated-but-load-bearing.** It prints a deprecation warning; Apple has
published **no removal date and no replacement**; an open request to Apple for a timeline and a
supported API (apple/containerization#737, 2026-05-12) is **unanswered**. Meanwhile Claude Code,
Codex, Gemini CLI, Goose and MXC all depend on it. **Treat as a dependency with an unscheduled expiry
— keep the policy layer separable from the enforcement backend so it can be swapped.**
**TCC is useless as our containment layer:** attribution is by *responsible process*, so anything run
from a terminal inherits **Terminal's** grants — if Terminal has Full Disk Access, so does every
unsandboxed child.

**Linux — Landlock ABI→kernel:** 1/5.13 filesystem · 4/**6.7** TCP bind+connect · 6/6.12 scope flags ·
8/7.0 TSYNC. Network rules are **ports only, no IPs, no hostnames, no UDP at all.** Metadata ops
(`chmod`, `stat`, `chdir`…) are unrestricted.
**bubblewrap gotcha:** on **Ubuntu 24.04+** the default AppArmor policy blocks unprivileged user
namespaces, so bwrap fails until a profile is installed — a real portability tax.

**Windows — the most bespoke.** OpenAI's Codex notably **rejected AppContainer and Windows Sandbox**
and instead uses dedicated local users + `WRITE_RESTRICTED` tokens carrying **synthetic random SIDs**,
with workspace ACLs carrying the matching SID, plus WFP rules scoped to that identity. Currently **the
only mainstream agent with real native Windows enforcement**. Known gaps: **no ETW events for
restricted-token creation** (near-zero auditability) and uninstall leaves users/ACLs/WFP filters
behind. **AppContainer fights a proxy design**: network isolation blocks loopback, exempted only by a
tool Microsoft says *"real applications should not rely on."* **Windows Sandbox** is Hyper-V-backed and
strong but **Pro/Enterprise/Education only**, ephemeral, not per-tool.

## The converged shape (reached independently by Anthropic, OpenAI and Microsoft)
**OS primitive for the filesystem + a forced local proxy for the network + the OS primitive is what
makes the proxy unavoidable.** *That last clause is the whole game.*

### ⛔ Consequence for our own proxy
Our SOCKS+DoH proxy is a **policy plane, not a boundary**. Proxy env vars are advisory; nothing forces
an arbitrary MCP server or subprocess through it, and a hostile process opens its own socket
(*"cooperative proxying filters only clients that honor proxy env vars; raw sockets bypass them"*).
It becomes real only when an OS layer removes every other route: Seatbelt deny-network-except-loopback
· bubblewrap netns removal + Unix-socket relay · Windows WFP scoped to the sandbox SID.
Goose additionally blocks `nc`/`socat`/`telnet` and raw sockets — a tunnelling binary inside a
loopback-allowed sandbox is a hole.

**Known bypasses even when enforcement is correct:** **domain fronting** (the proxy decides from the
client-supplied hostname without inspecting TLS) · **DNS tunnelling** (demonstrated exfiltrating from a
sandbox with direct internet severed) · abuse of any allowed host (gists, issue comments) · any
permitted Unix socket (`docker.sock` = the host). **Only TLS termination addresses the first two.**

## Cross-platform abstractions — both immature, both worth tracking
- **`@anthropic-ai/sandbox-runtime`** (Apache-2.0, v0.0.67 released 2026-07-23) — macOS + Linux
  production, **Windows alpha**. FS deny-then-allow, HTTP/HTTPS domain allowlist + SOCKS5, Unix
  sockets blocked by default. Its own README: *"even with domain allowlists, exfiltration vectors may
  exist."* **The obvious adopt for the containment design note's layer 5** rather than writing Seatbelt ourselves.
- **`microsoft/mxc`** (MIT, June 2026) — Windows/Linux/macOS, unified JSON policy. **Its README says
  current profiles are "overly permissive" and should NOT be treated as security boundaries.** Track,
  do not depend.

## Honest limits nobody escapes
- **OS primitives contain the process, never the credential.** A token readable inside the sandbox plus
  any allowed egress is an exfiltration path. → the **broker pattern** (secret never enters the
  sandbox) is the only answer; Claude Code's `credentials.mask` is it in production.
- **Data the agent may legitimately read can always leave** through a legitimately allowed host.
  Definitional. That is the scrubber's problem, not the sandbox's.
- **Policy self-widening** — if the agent can write to `$PATH`, `~/.bashrc` or its own settings, it
  escalates on the next run. **Keep the policy file outside the write set, symlinks resolved.**
- **Enforcement absent is usually silent** — the field's default is warn-and-run-unsandboxed. **Ours
  must be refuse-to-run** (the containment design note's layer 6).
- **Shared-kernel MAC is one kernel bug from irrelevant.** Only VMs address that, and we are not
  paying that price.

## Project opportunities (FILED + GATED)
1. **Adopt `sandbox-runtime`** for layer 5 rather than writing per-OS enforcement. Its Windows backend
   then becomes largely someone else's job — which is exactly the owner's adapt-later plan.
2. **Keep policy separable from backend** — the platforms differ in what they can *express*, so a
   shared policy format with swappable backends is the only shape that survives the move to Windows.
3. **Re-check `sandbox-exec` deprecation at every refresh.** An Apple removal announcement is an
   EVENT that resets this file's clock to zero.

## Sources (fetched 2026-07-23)
- github.com/apple/containerization/issues/737 (2026-05-12, unanswered)
- man7.org/linux/man-pages/man7/landlock.7.html · kernel.org Landlock docs
- github.com/anthropic-experimental/sandbox-runtime (v0.0.67, 2026-07-23) · github.com/microsoft/mxc
- code.claude.com/docs/en/sandboxing · blogs.windows.com "Windows platform security for AI agents" (2026-06-02)
- jonny-johnson.medium.com "A Deep Dive into Codex Windows Sandbox" (2026-05-21)
- innoq.com/en/blog/2026/03/dev-sandbox-network/ (2026-03-03)
- unit42.paloaltonetworks.com — DNS-tunnelling escape from AWS AgentCore sandbox
- eclecticlight.co (2025-11-08) + lapcatsoftware.com — TCC responsible-process attribution


---

## 2026-07-26 refresh — the Phase-4 build facts (ADR 0009: sandbox = precondition for unattended)

Live-fetched from code.claude.com/docs/en/sandboxing + github.com/anthropic-experimental/sandbox-runtime.

### Native /sandbox (Claude Code ≥2.1.0; we run 2.1.212)
- macOS: Seatbelt, NOTHING to install. Two independent layers: filesystem (write = workdir +
  session $TMPDIR only by default; read = everything except denials) and network (proxy outside
  the sandbox; NO domains pre-allowed; first-use prompt, session-sticky approval ≥2.1.191).
- Config keys (settings.json `sandbox`): `enabled` · `filesystem.allowWrite/denyWrite/denyRead/
  allowRead` (scopes MERGE; specific path wins) · `network.allowedDomains/deniedDomains` ·
  `excludedCommands` · `allowUnsandboxedCommands` (false = STRICT: the model's
  `dangerouslyDisableSandbox` escape hatch is ignored) · `failIfUnavailable` (true = hard fail,
  never silent fallback) · `credentials.files/envVars` with `deny` (≥2.1.187) or `mask`
  (≥2.1.199: sentinel value in-sandbox, real value injected at the proxy for listed hosts —
  the name-not-value pattern of D21/D22, shipped as a platform primitive).
- The sandbox DENIES writes to every settings.json scope + resolves symlinks (≥2.1.210) — a
  sandboxed command cannot widen its own policy. Git worktrees: shared .git writable EXCEPT
  hooks/ and config.
- ⚠️ DEFAULT READ POLICY STILL ALLOWS ~/.ssh and ~/.aws — protection requires explicit
  `credentials.files` deny entries. Not optional for our unattended profile.
- Escape hatch to gate: on sandbox failure the model may retry with
  `dangerouslyDisableSandbox: true` → add ask rule `Bash(dangerouslyDisableSandbox:true)`
  (or strict mode). `rm` against critical paths still prompts even in auto-allow.
- ⚠️ `allowAppleEvents` (needed for `open`/osascript — our deep-link-the-owner's-browser flow!)
  REMOVES code-execution isolation: sandboxed commands can launch apps unsandboxed. Decision
  for the browser tool: run deep-links OUTSIDE the sandbox as a gated action rather than
  weaken the whole sandbox. Flag for the D22 design.

### Recommended Phase-4 unattended profile (proposal, not yet decided)
`enabled:true · failIfUnavailable:true · allowUnsandboxedCommands:false ·
credentials.files: deny ~/.ssh, ~/.aws/credentials · credentials.envVars: deny/mask per relay
needs · allowedDomains: api.anthropic.com, localhost LM-Studio port, github.com (see exfil
caveat) · plus ask rule on dangerouslyDisableSandbox` — with the honest caveats: proxy decides
on hostname WITHOUT TLS inspection (domain fronting possible), and `github.com` in the
allowlist is itself an exfiltration channel (any repo reachable). Interactive owner-present
sessions stay exactly as today.

### sandbox-runtime (srt) — wrapping OUR local-model seats (containment is architectural, not prompting)
- `npm i -g @anthropic-ai/sandbox-runtime` → `srt "<cmd>"` or programmatic
  `SandboxManager.initialize(config)` + `wrapWithSandbox(cmd)`. Apache-2.0, beta research preview.
- Config (~/.srt-settings.json): `network.allowedDomains/deniedDomains/allowUnixSockets/
  allowLocalBinding` · `filesystem.denyRead/allowRead/allowWrite/denyWrite` (globs macOS-only).
- Known escapes, verbatim honesty: unix-socket grants (docker.sock = host), $PATH/.bashrc
  write escalation, proxy bypass by env-ignoring apps (Linux), domain fronting, broad-domain
  exfiltration. A wall, not a vault — layered WITH the no-tools ceiling, not replacing it.

### Version gates relevant to us (2.1.212 today)
credentials deny 2.1.187 ✅ · mask 2.1.199 ✅ · symlink-resolved settings denial 2.1.210 ✅ ·
filesystem.disabled 2.1.216 ✗ · rm-classifier routing 2.1.218 ✗ (upgrade also brings the
budget caps noted in claude-code-loops.md).

## Delta log (format demo — pending the owner's yes to make this the standing convention)
- **2026-07-26** · NEW: native /sandbox full config surface, credentials deny/mask (the
  name-not-value primitive), strict mode, settings self-protection, srt CLI/API + escape list,
  Phase-4 profile proposal, allowAppleEvents/D22 conflict flag. RE-VERIFIED UNCHANGED: Seatbelt
  as the macOS mechanism; bubblewrap+socat on Linux; "policy plane vs boundary" conclusion of
  the 2026-07-23 pass stands. NOT RE-CHECKED: Windows specifics (srt-win), container nesting.
