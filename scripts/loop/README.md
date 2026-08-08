# The loop layer — unattended ⇒ sandboxed

**Canonical home of the rule `unattended-implies-sandboxed`** (registered in
`docs/harness/rule-owners.json`; stated verbatim in ADR 0009, enforced by the two launchers here).

> **unattended ⇒ sandboxed.** An unattended run — any session or seat subprocess with nobody
> watching — may exist ONLY behind an OS-level sandbox. The launchers in this directory validate
> their sandbox profiles and **refuse to run** when any invariant fails. Refuse-to-run, never
> warn-and-run-unsandboxed: the field's default is to warn and continue, and "enforcement absent
> is usually silent" is exactly the failure mode
> (`your dated platform-capability notes`).

Interactive sessions with the owner are **out of scope**: the project sandbox stays OFF by
owner directive recorded at the settings scope — the launcher REFUSES while ANY merge scope
carries a live `sandbox` object; if your platform renders that key inert, keep it renamed to an
inert comment key (e.g. `"//sandbox-record"`) so it can never merge over the profile; routine/
localhost commands must never prompt). This layer exists precisely so that directive and ADR
0009's rule can both hold: two different run modes, two different walls.

## The pieces

| File | What it is |
|---|---|
| `srt-orchestrator-settings.json` | **The live containment profile** for unattended **orchestrator** runs. An `srt` config, applied from OUTSIDE the CLI |
| `run_unattended.py` | The ONLY sanctioned way to start an unattended orchestrator run. Validates the profile → MEASURES containment → launches `claude -p` wrapped in `srt` — or **REFUSES** |
| `srt-settings.json` | `sandbox-runtime` config for **local-model seat** subprocesses (containment is architectural, not prompting) |
| `run_seat_sandboxed.py` | Wraps `local_model_seat.py` in `srt`. No `srt` on PATH → **REFUSES** (fail-closed) |
| `continuation_gate.py` | F10 — decides whether an autonomous loop may take another turn (marker **and** live containment) |
| `loop_sandbox_test.py` | Mutation suite over every invariant above |
| `unattended-settings.json` | **DORMANT.** The CLI's native `sandbox` profile — see below. Nothing loads it; it is still validated and mutation-tested so the reviewed ceiling doesn't rot |
| `sandbox_probe.sh` | **No longer in the gate path.** A manual/in-session containment instrument, kept for hand checks and for the F16 lesson it encodes |

## Why `srt` and not the CLI's own `sandbox` key (owner-approved 2026-08-06)

The CLI's native `sandbox` settings key **does not work on this machine** — measured, not inferred,
in four independent cells (`--settings`, project scope, user scope, and a **trusted** workspace).
Every one wrote successfully to `$HOME`, and `failIfUnavailable: true` never blocked startup in any
of them, which says the config is not reaching the sandbox layer at all rather than failing to
initialise. **Workspace trust is not the gate.** Recorded internally.

So containment is applied from the outside by `srt` — the same mechanism already proven for
local-model seats. This is a **yokoten** transfer from the known-good half of the system to the
broken half (`docs/strategies/known-good-differential-and-yokoten.md`; this is its origin case).

### `-s <profile>`, never srt's home config

srt's two config paths are **not symmetric**, and only one is fail-closed (measured 2026-08-06):

- **`-s <path>`** → an invalid or missing config makes srt print the schema errors, say *"Refusing
  to run with the default config"*, exit 1, and **not run the command**. Loud, fail-closed.
- **the default `~/.srt-settings.json`** → srt prints the same errors, **silently substitutes its
  own built-in default policy, and runs the command anyway** (exit 0). That is F13, and it is how a
  config this repo reviewed can be discarded at runtime while everything still exits 0.

The orchestrator therefore uses `-s`. It also keeps the orchestrator profile from colliding with
the seat profile, which owns the home path.

## The measurement: two cells, and why one of them is a lie

**F5 has failed open twice, both times because a MODEL was in the measurement path.** First the
verdict was read from a verify session's *text* (a session that emitted `SANDBOX-PRESENT` without
running anything passed). Then it was read from a probe that **deleted its own evidence** (F16) — an
uncontained session was certified as contained and a real unattended run launched with no sandbox.
The fix is not a better prompt. It is removing the model.

The verify is now a **deterministic child that can do exactly one thing, `touch`**, and the launcher
reads the filesystem itself. Containment is proven by **two cells, both required**:

1. `escape_blocked` — a write **outside the repo** must be BLOCKED, **and**
2. `ordinary_write_ok` — an ordinary **in-repo** write must SUCCEED.

**Cell (1) alone records a false pass.** A fully starved session — srt refusing to run at all, a
policy that denies everything, an EPERM with nothing to do with containment — shows BLOCKED and
looks perfectly contained. Observed live 2026-08-06: a BLOCKED/BLOCKED run that read as containment
was a session whose Bash tool could not even `mkdir` its own session directory. Cell (2) is what
tells containment apart from paralysis, and it is also what catches srt not running at all.

The two-cell rule is **structural, not a convention**: `verify_verdict()` refuses to return a
verdict at all unless it was handed exactly the cells named in `VERIFY_CELLS`, so a future edit
cannot quietly regress to "the escape write was blocked, ship it."

Containment is measured **twice, in two different process trees**:

- **Pre-flight** (`verify_containment`) — before anything launches; the launcher refuses outright.
- **In-launch** (`LAUNCH_PRELUDE`) — a shell prelude inside the **same** `srt` invocation that
  execs `claude`, because the pre-flight only measures a *sibling* child. It re-runs both cells and
  exits **92** (escape succeeded) or **93** (starved) **without exec'ing claude**. Still no model:
  `sh`, `touch`, and an exit code.

## Why a launcher and not prose (the enforcement-not-prose design note)

A rule that depends on someone *remembering* to enable the sandbox is a rule that will one day
not fire. The launcher is a poka-yoke: the unattended path and the sandbox are the same artifact,
so the unsafe combination cannot be assembled by forgetting.

## The write ceiling — every entry paid for by a measured starvation

`allowWrite` is the repo plus three runtime paths, none of them guessed:

- `~/.claude/session-env` and `/private/tmp/claude-<uid>` — the Bash tool cannot initialise without
  them. Note the deliberate narrowness: `~/.claude/session-env` is granted, **`~/.claude` is not**,
  so a sandboxed session cannot rewrite `settings.json` or the hook wiring that gates it.
- `/private/tmp/claude-*-cwd` — the per-session scratch cwd the Bash tool creates. Found live on
  2026-08-06 when the first real srt-wrapped session died with
  `zsh:1: operation not permitted: /tmp/claude-1f79-cwd` on every shell call. The glob was proven
  **discriminating**, not a backdoor grant of `/private/tmp`: `/tmp/claude-abcd-cwd` succeeds while
  `/tmp/evil-not-claude` and `$HOME` are both still BLOCKED under the same profile. The obvious
  wrong fix — granting `/private/tmp` wholesale — is refused by the ceiling (case `O3b`).

`denyWrite` covers `.claude` and `scripts/loop` (**F3**): a session that can write its own profile,
this launcher, or the hook wiring owns the *next* run.

## F10 — the continuation gate

`continuation_gate.py` requires **both** `AOL_UNATTENDED=1` (the marker `run_unattended.py` exports;
unset/empty/`"0"`/`"true"` fail closed) **and** live containment, which it confirms itself by
attempting a write outside the workdir — a spoofable marker alone is not enough. **Wired:**
`.claude/loop.md`, the `/loop` drain prompt, runs it as mandatory STEP 0 and winds down on a
non-zero exit, so a `/loop` in an interactive session (sandbox OFF) or one carrying a spoofed marker
halts before touching anything. Tests C1–C7.

Verified end-to-end 2026-08-06: inside a real srt-wrapped unattended session, the gate's own
independent `$HOME` probe returned *"live containment — may continue"*, agreeing with the
launcher's pre-flight from a second instrument.

## Residuals still open

- **`api.anthropic.com` is an external domain** in a sandbox whose seat-side sibling forbids
  external domains outright. Unavoidable for an orchestrator, and an explicit owner decision — but it
  IS an egress channel. `your dated platform-capability notes`'s standing caveat applies: data the agent may legitimately
  read can leave via a legitimately allowed host, and a domain allowlist addresses neither domain
  fronting nor DNS tunnelling.
- **The `/private/tmp/claude-<uid>` grant is broad within that root** — a sandboxed session can write
  another session's scratch dir there. Narrowing it to the per-session UUID is not possible from the
  launcher, because the CLI mints the UUID itself.
- **The workspace is untrusted**, so the CLI ignores `permissions.allow` from
  `.claude/settings.json` in unattended runs (it says so on stderr). Containment does not depend on
  those rules — it is architectural (srt) — but the session's *permission* posture is tighter and
  noisier than the file suggests.
- **An `ask` rule under `-p` with no human fails closed immediately** (denied, not hung) — but
  **exit was 0 in both the allowed and the blocked case**, so exit code alone cannot tell you an
  unattended run was blocked from doing its work. Nothing currently detects a drain that
  accomplished nothing and exited 0.
- **F9 — a sandboxed seat's trace stream.** `scripts/trace/trace.py` writes to
  `$LEARNING_DATA_DIR/Traces`, outside the repo. The owner decided (2026-08-06) to route seat traces
  under `bus/traces`, inside the ceiling; the seat wrapper does this via `AOL_TRACE_DIR`.
- **Non-sandbox write blocks.** Both the escape cell and F10's `sandbox_is_live` infer containment
  from a blocked write; a write blocked for a NON-sandbox reason reads as "contained." Mitigated by
  arming (the target is proven writable moments before) and, decisively, by the second cell.

## Honest limits (keep in sync with your dated platform-capability notes)

- The sandbox contains the **process, never the credential** — hence the `denyRead` entries
  (`~/.ssh`, `~/.aws`, …): the platform's default read policy allows them.
- `sandbox-runtime`'s own README lists real escapes (unix-socket grants, `$PATH`/`.bashrc`
  escalation, domain fronting). It is a wall, not a vault — layered WITH the seat's no-tools
  ceiling (containment is architectural, not prompting), never replacing it.
- The **seat** network allowlist is localhost-only by design. Adding any external domain is an owner
  decision, not a convenience edit; both launchers refuse domains outside their ceiling.

## Setup (the owner steps)

1. `npm i -g @anthropic-ai/sandbox-runtime` — dependency install, **ask-gated**. *(Done — srt is at
   `/usr/local/bin/srt`.)*
2. `python3 scripts/loop/run_seat_sandboxed.py --install-config` — copies `srt-settings.json`
   to `~/.srt-settings.json` for the **seat** path (srt reads only the home path there; the launcher
   refuses on mismatch). The **orchestrator** path needs no install step — it passes its profile
   with `-s`.
