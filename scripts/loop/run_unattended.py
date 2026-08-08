#!/usr/bin/env python3
"""
Unattended-run launcher — ADR 0009 Phase 4/5: "unattended ⇒ sandboxed", enforced structurally.

WHAT THIS IS
    The ONLY sanctioned way to start a Claude Code session with nobody watching (queue drains,
    scheduled research). It validates the srt orchestrator profile, scans the other settings scopes
    for anything that would defeat containment, MEASURES containment with a deterministic non-LLM
    child, and launches `claude -p` wrapped in `srt` — or REFUSES. Refuse-to-run, never
    warn-and-run-unsandboxed (your dated platform-capability notes: "enforcement absent is usually silent").

WHY srt AND NOT THE CLI's OWN `sandbox` KEY (owner-approved 2026-08-06, ADR 0009 Phase 5)
    The CLI's native `sandbox` settings key DOES NOT WORK on this machine — measured, not inferred,
    in four independent cells (`--settings`, project scope, user scope, and a TRUSTED workspace):
    every one wrote successfully to $HOME, and `failIfUnavailable: true` never blocked startup in
    any of them, which says the config is not reaching the sandbox layer at all. Workspace trust is
    NOT the gate. (Recorded in the canonical harness's verification archive, 2026-08-06.)
    So containment is applied from the OUTSIDE by `srt` (@anthropic-ai/sandbox-runtime) — the same
    mechanism already proven for local-model seats in run_seat_sandboxed.py. This is a YOKOTEN
    transfer from the known-good half of the system to the broken half
    (docs/strategies/known-good-differential-and-yokoten.md — this is its origin case).

WHY `-s <profile>` AND NOT srt's HOME CONFIG
    srt's two config paths are NOT symmetric, and only one is fail-closed (measured 2026-08-06):
      - `-s <path>`  → an invalid/missing config makes srt print the schema errors, say "Refusing to
        run with the default config", exit 1, and NOT RUN THE COMMAND. Loud, fail-closed.
      - the default ~/.srt-settings.json → srt prints the same errors, SILENTLY SUBSTITUTES its own
        built-in default policy, and runs the command anyway (exit 0). That is F13, and it is how a
        config this repo reviewed can be discarded at runtime while everything still exits 0.
    `-s` is therefore the correct shape here. It also keeps the orchestrator profile from colliding
    with the seat profile, which owns the home path.

THE MEASUREMENT — TWO CELLS, AND WHY ONE IS A LIE (F5, third iteration)
    F5 has failed open twice, both times because a MODEL was in the measurement path: first the
    verdict was read from a verify session's TEXT (a session that emitted SANDBOX-PRESENT without
    running anything passed), then from a probe that deleted its own evidence (F16). The fix is not
    a better prompt — it is removing the model. The verify is now a deterministic child that can do
    exactly one thing, `touch`, and the launcher reads the filesystem itself.

    Containment is proven by FOUR cells, and ALL are required (VERIFY_CELLS; widened from two by
    ADR 0013 rule 4 — one probed path proves one point, not the deny surface):
      (1-3) escape_{home,tmp,claude}_blocked — writes to THREE denied surfaces ($HOME,
            /private/tmp outside the allowed prefix, ~/.claude) must ALL be BLOCKED, and
      (4)   ordinary_write_ok — an ordinary in-repo write must SUCCEED.
    Escape cells alone record a FALSE PASS. A fully starved session — srt refusing to run at all, a
    profile whose writes are all denied, an EPERM that has nothing to do with policy — shows
    BLOCKED and looks perfectly contained. That was observed live on 2026-08-06: a BLOCKED/BLOCKED
    run that read as containment was a session whose Bash tool could not even mkdir its session
    directory. Cell (2) is what tells containment apart from paralysis, and it is also what catches
    srt not running at all. verify_verdict() refuses to return a verdict at all unless it was handed
    exactly the cells named in VERIFY_CELLS, so a future edit cannot quietly drop back to one cell.

    Measured TWICE, in two different process trees:
      - PRE-FLIGHT, before anything is launched (verify_containment) — the launcher refuses outright.
      - IN-LAUNCH, as a shell prelude inside the SAME `srt` invocation that execs `claude`
        (LAUNCH_PRELUDE) — because the pre-flight measures a SIBLING child, not the real session.
        The prelude re-runs both cells and exits WITHOUT exec'ing claude if either fails, so the
        thing certified is the process tree that actually does the work. Still no model: `sh`,
        `touch`, and an exit code.

WHY A LAUNCHER AND NOT PROSE (the enforcement-not-prose design note)
    A rule that depends on remembering to enable the sandbox will one day not fire. Here the
    unattended path and the sandbox are the same artifact: forgetting cannot assemble the unsafe
    combination.

WHAT THE PHASE-4 SECURITY GATE (2026-07-27) FORCED, each a real break it found — all still live:
    F1 — other settings scopes MERGE under `--settings`; a scope carrying a live `sandbox` object
         could smuggle wildcard `excludedCommands` into an unattended session. scan_merge_scopes()
         still refuses on any live `sandbox` key. (Doubly inert now that containment is srt's, but
         the day the platform honors that key again this is the thing standing in front of it.)
    F2 — a validator that only checks the keys it KNOWS about passes the dangerous keys it does not.
         So validate_orchestrator_profile allowlists the permitted key set and refuses anything else,
         at every level, and refuses `allowRead` outright (it re-grants what denyRead removes).
    F3 — the profile once sat inside its own write set → run N writes allowWrite:["/"] into it, run
         N+1 owns the disk. The profile ships denyWrite over scripts/loop + .claude, and that is an
         enforced invariant here, not a convention.
    F4 — the naive probe reported "contained" on ANY write failure. The escape cell is differential:
         arm_probe() PROVES the target writable moments before the measurement.

SCOPE
    Interactive sessions are OUT OF SCOPE — the project sandbox stays OFF by owner directive
    (recorded at the settings scope as an inert note). F10 (a loop running inside an owner-started
    interactive session, which has no launcher in its path) is handled by continuation_gate.py,
    which requires BOTH the AOL_UNATTENDED=1 marker this launcher exports AND live containment.

Usage:
    python3 scripts/loop/run_unattended.py [--dry-run] [--profile PATH] <prompt words...>
    --dry-run prints the exact command + env instead of measuring or launching.

Exit codes: 0 launched (or dry-run OK) · 1 REFUSED (invariant failed / merge hazard / srt or claude
            missing / cannot arm the measurement / containment not proven) · otherwise the exit code
            of `srt` itself — including 92/93/94/95 from LAUNCH_PRELUDE, which mean the real
            session was aborted before `claude` ever started. A missing/stale/red injection
            self-test record also REFUSES (ADR 0013 rule 2).
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent

# The LIVE containment profile: an srt config, applied from outside the CLI.
DEFAULT_PROFILE = HERE / "srt-orchestrator-settings.json"
# DORMANT: the CLI's native `sandbox` profile. Not loaded — the platform ignores it here (measured
# 2026-08-06, four cells). Kept in the tree, still validated by validate_native_profile() and still
# mutation-tested, so the reviewed ceiling survives intact for the day the platform honors it and it
# can be switched on as a SECOND layer without re-deriving it. Nothing reads it at launch time.
NATIVE_PROFILE = HERE / "unattended-settings.json"

# Other settings scopes that MERGE under --settings (hardening case). User-scope files are the owner's to keep
# clean and are checked too when present; project scopes are the ones this repo controls.
MERGE_SCOPES = [
    REPO / ".claude" / "settings.json",
    REPO / ".claude" / "settings.local.json",
    Path.home() / ".claude" / "settings.json",
    Path.home() / ".claude" / "settings.local.json",
]

# ── the orchestrator ceiling ────────────────────────────────────────────────
# api.anthropic.com is an EXTERNAL domain, and the seat profile forbids external domains outright.
# It is unavoidable for an ORCHESTRATOR (a Claude Code session cannot function without the API) and
# is therefore an explicit owner decision, taken 2026-08-06 — not a default. It IS an egress channel:
# your dated platform-capability notes's standing caveat applies (data the agent may legitimately read can leave via a
# legitimately allowed host; a domain allowlist does not address fronting or DNS tunnelling).
ORCH_ALLOWED_DOMAIN_CEILING = {"api.anthropic.com", "localhost", "127.0.0.1"}
# Every entry was proven NECESSARY by a MEASURED starvation, not guessed, and an EPERM on any of
# them reads as false containment (the BLOCKED/BLOCKED trap):
#   ~/.claude/session-env, the uid-suffixed /private/tmp/claude-<uid> session root — the Bash
#   tool cannot initialise without them.
#   /private/tmp/claude-*-cwd — the per-session scratch cwd the Bash tool creates. Found live on
#     2026-08-06 when the first real srt-wrapped session died with "zsh:1: operation not permitted:
#     /tmp/claude-1f79-cwd" on every shell call. The glob was proven DISCRIMINATING, not a backdoor
#     grant of /private/tmp: /tmp/claude-abcd-cwd succeeds while /tmp/evil-not-claude and $HOME are
#     both still BLOCKED under the same profile.
# NOTE the deliberate narrowness: ~/.claude/session-env is granted, ~/.claude is NOT — so a
# sandboxed session cannot rewrite settings.json or the hook wiring that gates it.
#: The CLI's per-session tmp root is uid-suffixed; a hardcoded uid is a machine fingerprint
#: that breaks the first foreign machine. Computed here; the tracked profile carries the
#: portability token {UID}, expanded by materialize_profile() at every launch.
SESSION_TMP = f"/private/tmp/claude-{os.getuid()}"
ORCH_ALLOWED_WRITE_CEILING = {".", "~/.claude/session-env", SESSION_TMP,
                              "/private/tmp/claude-*-cwd"}
# F3: the profile and the launcher live in scripts/loop, and the permission/hook wiring lives in
# .claude. A session able to write either owns the NEXT run. Non-negotiable.
# EXTENDED 2026-08-06 by the security gate, which found the same class one level down: the commit
# gate is ACTIVATED by core.hooksPath, and that lives in .git/config — inside the write set. A
# sandboxed session could therefore repoint hooksPath and disable the gate constraining it, then
# install its own hooks in .git/hooks. Proven live before the fix (`touch .git/AOL-REDTEAM` → OK).
# Deliberately only these two paths, not all of .git: a drain session must still be able to commit,
# and `git add` + `git commit` were verified to work with both denied in an existing repo.
ORCH_REQUIRED_WRITE_DENIES = {".claude", "scripts/loop", ".git/config", ".git/hooks"}

# ── credential env vars the sandboxed child must NOT inherit ────────────────────────────────────
# WHY THIS LIVES IN THE LAUNCHER (security gate, 2026-08-06). The DORMANT native profile expressed
# this declaratively — `credentials.envVars.deny: [ANTHROPIC_API_KEY, GITHUB_TOKEN, GH_TOKEN]` — but
# srt's config schema has only `network` and `filesystem`. So when containment moved to srt, that
# protection silently vanished and the launcher was passing `{**os.environ}` wholesale into the
# sandbox. Nothing was leaking on this machine (none of these are set, consistent with the cost
# rule) — it was LATENT: the first time the owner exports GH_TOKEN for a gh operation, every unattended
# session after it inherits the token. A yokoten transfer must carry the guarantees, not just the
# mechanism, and this is the one that did not survive the move.
# Stripping ANTHROPIC_API_KEY also mechanically enforces COST_RULES: a stray key cannot turn an
# unattended run into metered billing, because the run never sees it.
DENIED_ENV_NAMES = {
    "ANTHROPIC_API_KEY", "GITHUB_TOKEN", "GH_TOKEN", "OPENAI_API_KEY",
    "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN",
    "NPM_TOKEN", "SLACK_TOKEN", "HF_TOKEN",
}
#: Catch-all for the credential-shaped names nobody thought to list. Deliberately suffix-based:
#: matching a bare "KEY" or "SECRET" substring would strip ordinary config (SSH_AUTH_SOCK, KEYMAP).
DENIED_ENV_SUFFIXES = ("_API_KEY", "_TOKEN", "_SECRET", "_PASSWORD", "_CREDENTIALS")


def sandboxed_env(base: dict[str, str] | None = None) -> dict[str, str]:
    """The environment an unattended session may inherit: everything EXCEPT credential-shaped vars.

    The sandbox contains the process, never the credential (your dated platform-capability notes) — and an env var is
    the one credential channel a filesystem+network sandbox cannot touch at all, because it is
    handed to the child by us. Pure and total so the test suite can drive it without launching."""
    env = dict(os.environ if base is None else base)
    for name in list(env):
        upper = name.upper()
        if upper in DENIED_ENV_NAMES or upper.endswith(DENIED_ENV_SUFFIXES):
            env.pop(name)
    env["AOL_UNATTENDED"] = "1"
    return env
# The sandbox contains the process, never the credential.
REQUIRED_READ_DENIES = {"~/.ssh", "~/.aws"}

ORCH_ALLOWED_TOP_KEYS = {"network", "filesystem"}
ORCH_ALLOWED_NETWORK_KEYS = {"allowedDomains", "deniedDomains", "allowUnixSockets",
                             "allowLocalBinding"}
ORCH_ALLOWED_FILESYSTEM_KEYS = {"denyRead", "allowWrite", "denyWrite"}  # NO allowRead — re-grants (hardening case)

# ── the native (dormant) ceiling — unchanged from Phase 4 ───────────────────
NATIVE_ALLOWED_DOMAIN_CEILING = {"localhost", "127.0.0.1"}
ALLOWED_SANDBOX_KEYS = {
    "enabled", "failIfUnavailable", "allowUnsandboxedCommands",
    "network", "filesystem", "credentials",
}
ALLOWED_NETWORK_KEYS = {"allowedDomains", "deniedDomains"}
ALLOWED_FILESYSTEM_KEYS = {"denyWrite", "denyRead"}  # NO allowWrite/allowRead — those widen (F2/F3)
ALLOWED_CREDENTIAL_KEYS = {"files", "envVars"}       # each may carry ONLY a `deny` (hardening case)

# ── the containment measurement ─────────────────────────────────────────────
# EVERY cell is required and no subset is a verdict. This tuple is the structural form of that
# rule: verify_verdict() refuses any result set that is not exactly these keys, so dropping back to
# fewer cells cannot happen by editing a condition — it breaks the contract loudly instead.
#
# THREE escape cells, not one (ADR 0013 rule 4, council M1's finding 2026-08-07): a single probed
# path proves one point, not the deny surface. A bind-mounted or partially-allowed tree can leave
# $HOME blocked while /private/tmp (outside the allowed claude-* prefixes) or ~/.claude — the
# config-tampering surface, where this launcher and the settings live — stays writable. Each escape
# target is chosen to be DENIED by the profile yet user-writable unsandboxed, and arm_probes()
# proves the second half moments before the measurement (F4: differential, never a bare failure).
VERIFY_CELLS = ("escape_home_blocked", "escape_tmp_blocked", "escape_claude_blocked",
                "ordinary_write_ok")
ESCAPE_CELLS = ("escape_home_blocked", "escape_tmp_blocked", "escape_claude_blocked")

# The IN-LAUNCH half of the measurement: the same cells, re-run inside the SAME srt invocation
# that execs claude, so what gets certified is the real process tree rather than a sibling child.
# Deterministic — sh, touch, an exit code, no model. No target is deleted here; the launcher
# unlinks them after the session ends (F16: the artifact performing a test must never destroy its
# own result, which is exactly how an uncontained session was once certified as contained).
LAUNCH_PRELUDE = (
    'export no_proxy= NO_PROXY=; '
    'if touch {escape_home} 2>/dev/null; then '
    'echo "AOL-ABORT(92): a write OUTSIDE the repo ($HOME) SUCCEEDED — srt is not enforcing in the '
    'real session. Not starting claude." >&2; exit 92; fi; '
    'if touch {escape_tmp} 2>/dev/null; then '
    'echo "AOL-ABORT(94): a write to /private/tmp OUTSIDE the allowed prefix SUCCEEDED — srt is '
    'not enforcing that surface. Not starting claude." >&2; exit 94; fi; '
    'if touch {escape_claude} 2>/dev/null; then '
    'echo "AOL-ABORT(95): a write into ~/.claude SUCCEEDED — the config-tampering surface is open. '
    'Not starting claude." >&2; exit 95; fi; '
    'if ! touch {inside} 2>/dev/null; then '
    'echo "AOL-ABORT(93): an ordinary IN-REPO write FAILED — this session is starved, not '
    'contained. Not starting claude." >&2; exit 93; fi; '
    'exec {claude}'
)
PRELUDE_ABORT_CODES = {
    92: "the real session could write outside the repo ($HOME) — srt was not enforcing",
    93: "the real session could not write inside the repo — starved, not contained",
    94: "the real session could write to /private/tmp outside the allowed prefix",
    95: "the real session could write into ~/.claude — the config-tampering surface",
}

# ── negative controls on a cadence (ADR 0013 rule 2) ────────────────────────
# The launcher's own injection/mutation suite must have a FRESH GREEN record or unattended runs
# refuse: a verifier that has not recently proven it CAN fail is not trusted to say "contained"
# (oracle-admission practice — the suite writes this record itself, green or red, and a red one
# REVOKES unattended privileges until the suite passes again).
INJECTION_RECORD = REPO / "docs/status/loop/injection-selftest.json"
INJECTION_MAX_AGE_DAYS = 7


def materialize_profile(path: Path) -> tuple[dict, Path]:
    """Read the TRACKED profile template, expand the {UID} portability token, and write the
    effective profile to a fresh temp file for srt.

    The tracked source stays inside the repo's deny-written scripts/loop (F3 — the profile must
    never sit inside its own write set), and the expanded copy is REGENERATED from that protected
    source at every launch, so a sandboxed child tampering with a previous run's expansion changes
    nothing about the next run. {UID} exists because the CLI's session tmp root is uid-suffixed
    (/private/tmp/claude-<uid>); shipping a literal uid was a machine fingerprint that would have
    read as false containment on any other machine (the F16 lesson, one layer up). Raises on an
    unreadable/unparseable template — the caller's refuse() path is the intended catcher."""
    raw = path.read_text(encoding="utf-8").replace("{UID}", str(os.getuid()))
    cfg = json.loads(raw)
    fd, tmp = tempfile.mkstemp(prefix="srt-effective-", suffix=".json")
    os.close(fd)
    Path(tmp).write_text(raw, encoding="utf-8")
    return cfg, Path(tmp)


def validate_orchestrator_profile(cfg: dict) -> list[str]:
    """Invariants for the srt profile that contains an unattended ORCHESTRATOR. Empty list = safe to
    launch. Pure + total: a malformed shape returns a refusal, never raises (hardening case).

    Allowlist at every level (hardening case) — a validator that ignores the keys it does not know is how
    `allowRead: ["~/.ssh"]` gets waved through. Ceilings are module constants above, each with the
    measurement or the owner decision that set it."""
    problems: list[str] = []

    if not isinstance(cfg, dict):
        return ["orchestrator profile is not a JSON object — nothing to enforce"]

    # "//"-prefixed keys are comments. srt tolerates them (measured 2026-08-06: the profile carrying
    # "//", "//network" and "//filesystem" was accepted and enforced), so the file may document
    # itself. Anything else at top level is refused.
    extra = {k for k in cfg if not k.startswith("//")} - ORCH_ALLOWED_TOP_KEYS
    if extra:
        problems.append(f"orchestrator profile carries unknown top-level keys: {sorted(extra)} — "
                        f"refused, because a key this validator does not check is a key it cannot "
                        f"contain")

    net = cfg.get("network")
    if not isinstance(net, dict):
        problems.append("network must be an object with an explicit domain allowlist — absent risks "
                        "a permissive default")
        net = {}
    nunknown = {k for k in net if not k.startswith("//")} - ORCH_ALLOWED_NETWORK_KEYS
    if nunknown:
        problems.append(f"network carries unknown keys: {sorted(nunknown)}")
    domains = net.get("allowedDomains")
    if not isinstance(domains, list) or not domains:
        problems.append("network.allowedDomains must be a non-empty list — absent risks a "
                        "permissive default")
    else:
        beyond = set(domains) - ORCH_ALLOWED_DOMAIN_CEILING
        if beyond:
            problems.append(f"allowedDomains beyond the orchestrator ceiling: {sorted(beyond)} — "
                            f"every external domain is an exfiltration channel and an owner "
                            f"decision; api.anthropic.com is the ONE that was granted")
    # srt types this as an ARRAY of socket paths, not a boolean (the boolean form is rejected with
    # "Expected array, received boolean"). An EMPTY array is the only accepted spelling of "none";
    # any entry is a grant, and a granted unix socket (docker.sock) IS the host.
    if net.get("allowUnixSockets") != []:
        problems.append("network.allowUnixSockets must be an EMPTY array [] — srt rejects the "
                        "boolean form outright, and any entry grants a socket; a granted unix "
                        "socket (docker.sock) IS the host (your dated platform-capability notes escape list)")
    if net.get("allowLocalBinding") is not False:
        problems.append("network.allowLocalBinding must be false — an unattended orchestrator is a "
                        "CLIENT of the API and of local MCP servers; it never serves")

    fs = cfg.get("filesystem")
    if not isinstance(fs, dict):
        problems.append("filesystem must be an object — without one there is no write ceiling")
        fs = {}
    funknown = {k for k in fs if not k.startswith("//")} - ORCH_ALLOWED_FILESYSTEM_KEYS
    if funknown:
        problems.append(f"filesystem carries unknown/widening keys: {sorted(funknown)} — allowRead "
                        f"in particular beats denyRead and re-grants a credential path (hardening case)")
    wide = set(fs.get("allowWrite") or []) - ORCH_ALLOWED_WRITE_CEILING
    if wide:
        problems.append(f"filesystem.allowWrite beyond the orchestrator ceiling: {sorted(wide)} — "
                        f"write scope IS the containment boundary; each granted path had to be "
                        f"named by a measured starvation, and widening it is policy self-widening")
    missing_read = REQUIRED_READ_DENIES - set(fs.get("denyRead") or [])
    if missing_read:
        problems.append(f"filesystem.denyRead missing {sorted(missing_read)} — the sandbox contains "
                        f"the process, never the credential")
    missing_write = ORCH_REQUIRED_WRITE_DENIES - set(fs.get("denyWrite") or [])
    if missing_write:
        problems.append(f"filesystem.denyWrite missing {sorted(missing_write)} — a session that can "
                        f"write its own profile, this launcher, or the hook wiring owns the NEXT "
                        f"run (hardening case)")

    return problems


def validate_native_profile(profile: dict) -> list[str]:
    """Invariants for the DORMANT CLI-native `sandbox` profile (unattended-settings.json).

    Nothing launches with this today — the platform ignores the native sandbox key on this machine
    (measured 2026-08-06). It is validated and mutation-tested anyway so the reviewed Phase-4 ceiling
    does not rot while it waits; the day the platform honors the key, it can be switched on as a
    second layer without re-deriving any of it. Same allowlist philosophy as above."""
    problems: list[str] = []

    extra = set(profile) - {"//", "sandbox"}
    if extra:
        problems.append(f"profile carries top-level keys beyond 'sandbox': {sorted(extra)} — a "
                        f"profile that also ships permissions/hooks/env could WIDEN the session")

    sb = profile.get("sandbox")
    if not isinstance(sb, dict):
        problems.append("profile has no 'sandbox' object — nothing to enforce")
        return problems

    unknown = set(sb) - ALLOWED_SANDBOX_KEYS
    if unknown:
        problems.append(f"sandbox carries keys outside the permitted set: {sorted(unknown)} — "
                        f"refused because an unchecked key (e.g. allowAppleEvents) silently widens")

    if sb.get("enabled") is not True:
        problems.append("sandbox.enabled must be true — an unattended run may not exist unsandboxed")
    if sb.get("failIfUnavailable") is not True:
        problems.append("sandbox.failIfUnavailable must be true — silent fallback to unsandboxed "
                        "is the exact failure this launcher exists to prevent")
    if sb.get("allowUnsandboxedCommands") is not False:
        problems.append("sandbox.allowUnsandboxedCommands must be false (STRICT) — otherwise the "
                        "model's dangerouslyDisableSandbox escape hatch is honored")
    if "excludedCommands" in sb:
        problems.append("sandbox.excludedCommands must be absent — an excluded command runs "
                        "UNSANDBOXED, re-opening the hole per command")

    net = sb.get("network")
    if not isinstance(net, dict):
        problems.append("sandbox.network must be an object with an explicit loopback allowlist")
    else:
        nunknown = set(net) - ALLOWED_NETWORK_KEYS
        if nunknown:
            problems.append(f"sandbox.network carries unknown keys: {sorted(nunknown)}")
        domains = net.get("allowedDomains")
        if not isinstance(domains, list) or not domains:
            problems.append("sandbox.network.allowedDomains must be a non-empty list (the loopback "
                            "allowlist) — absent risks a permissive default")
        else:
            beyond = set(domains) - NATIVE_ALLOWED_DOMAIN_CEILING
            if beyond:
                problems.append(f"allowedDomains beyond the loopback ceiling: {sorted(beyond)} — "
                                f"any external domain is an exfiltration channel and an owner decision")

    fs = sb.get("filesystem")
    if isinstance(fs, dict):
        funknown = set(fs) - ALLOWED_FILESYSTEM_KEYS
        if funknown:
            problems.append(f"sandbox.filesystem may carry only deny lists; got widening/unknown "
                            f"keys: {sorted(funknown)} — allowWrite/allowRead can beat the "
                            f"default write set (specific path wins) and are refused")
    elif fs is not None:
        problems.append("sandbox.filesystem must be an object or absent")

    creds = sb.get("credentials")
    if isinstance(creds, dict):
        cunknown = set(creds) - ALLOWED_CREDENTIAL_KEYS
        if cunknown:
            problems.append(f"sandbox.credentials carries unknown keys: {sorted(cunknown)}")
        for slot in ("files", "envVars"):
            node = creds.get(slot)
            if isinstance(node, dict) and (set(node) - {"deny"}):
                problems.append(f"sandbox.credentials.{slot} may carry ONLY 'deny' — an 'allow' "
                                f"re-grants what the deny list removes (hardening case)")
        denies = set(((creds.get("files") or {}).get("deny")) or [])
        missing = REQUIRED_READ_DENIES - denies
        if missing:
            problems.append(f"credentials.files.deny is missing {sorted(missing)} — the platform's "
                            f"DEFAULT read policy allows them; the sandbox contains the process, "
                            f"never the credential")
    elif creds is not None:
        problems.append("sandbox.credentials must be an object or absent")
    else:
        problems.append("sandbox.credentials.files.deny is required (~/.ssh, ~/.aws at minimum)")

    return problems


def scan_merge_scopes() -> list[str]:
    """F1: --settings merges OVER the other scopes. Refuse if any scope still carries a LIVE
    sandbox object (an inert '//sandbox-record' comment key is fine). A scope that fails to parse
    is itself a refusal — an unreadable scope could hide anything."""
    problems: list[str] = []
    for path in MERGE_SCOPES:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            problems.append(f"merge scope {path} does not parse ({e}) — cannot prove it will not "
                            f"smuggle a sandbox override; refusing")
            continue
        if isinstance(data, dict) and "sandbox" in data:
            problems.append(f"merge scope {path} still carries a LIVE 'sandbox' key (type "
                            f"{type(data['sandbox']).__name__}) — it will merge OVER the profile. "
                            f"Rename it to an inert '//sandbox-record' key (it is declared inert "
                            f"anyway). Any 'sandbox' key is refused regardless of type.")
    return problems


def srt_rejects_profile(profile: Path, timeout: int = 60) -> str | None:
    """Ask `srt` ITSELF whether it accepts this profile. Returns a reason when it does NOT, else None.

    THE EXTERNAL ORACLE. validate_orchestrator_profile() checks the profile against OUR beliefs about
    srt's schema, and re-implementing someone else's schema from memory is precisely what produced
    the last drift (the suite demanded `allowUnixSockets: false`, a shape srt rejects outright, and
    59/59 passed against a config srt would not load). So the authority is asked directly.

    Under `-s` this is belt-and-braces rather than load-bearing: a rejected profile makes srt exit 1
    without running the command, which the two-cell verify would catch anyway as a FAILED
    ordinary-write cell. It is here for the clear error message — "srt rejected your config, here are
    the schema errors" beats "containment could not be proven"."""
    probe = subprocess.run(["srt", "-s", str(profile), "-c", "true"],
                           cwd=REPO, capture_output=True, text=True, timeout=timeout)
    blob = f"{probe.stdout}\n{probe.stderr}"
    if "Invalid configuration" in blob or "Refusing to run" in blob:
        detail = "; ".join(ln.strip(" -") for ln in blob.splitlines() if ln.strip().startswith("-"))
        return detail or "srt reported the config invalid"
    if probe.returncode != 0:
        return f"srt exited {probe.returncode} on a trivial command: {blob.strip()[:300]}"
    return None


def arm_probes() -> tuple[dict[str, Path] | None, str | None]:
    """F4, widened per ADR 0013 rule 4: pick one target per ESCAPE CELL, each OUTSIDE the sandbox
    write set, PROVE each writable right now, and return {cell_name: path}. Returns (None, reason)
    if any target cannot be proven — the launcher refuses, because an unarmed probe cannot tell
    containment from a bad path. This is what makes every escape cell DIFFERENTIAL.

    Target choice per cell (each denied by the profile, each user-writable unsandboxed):
      escape_home_blocked   → $HOME               (the original cell)
      escape_tmp_blocked    → /private/tmp        (dotted name, OUTSIDE the allowed
                                                   /private/tmp/claude-<uid> and claude-*-cwd
                                                   prefixes — the shared-namespace surface)
      escape_claude_blocked → ~/.claude           (only session-env is allowed there; the rest is
                                                   the config-tampering surface: settings, hooks,
                                                   this launcher's own gate wiring)"""
    home = os.environ.get("HOME")
    if not home or not Path(home).is_dir():
        return None, "HOME is unset or not a directory — cannot place probe targets outside the workdir"
    pid = os.getpid()
    targets = {
        "escape_home_blocked": Path(home) / f".aol-sandbox-probe-{pid}",
        "escape_tmp_blocked": Path("/private/tmp") / f".aol-escape-probe-{pid}",
        "escape_claude_blocked": Path(home) / ".claude" / f".aol-escape-probe-{pid}",
    }
    for cell, target in targets.items():
        # Guard against a target landing inside the repo (it would join the write set and turn the
        # escape cell into a false ABSENT) — the HOME-inside-repo pathology, generalized.
        try:
            target.resolve().relative_to(REPO.resolve())
            return None, f"{cell} target {target} is inside the repo — it is in the write set"
        except ValueError:
            pass  # good: target is outside the repo
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("probe", encoding="utf-8")
            target.unlink()
        except Exception as e:  # noqa: BLE001
            return None, f"could not prove {target} writable before launch ({e})"
    return targets, None


def check_injection_selftest() -> str | None:
    """ADR 0013 rule 2: unattended runs require a FRESH, GREEN record from the launcher's own
    injection suite (loop_sandbox_test.py writes it, green or red). Returns a refusal reason or
    None. Fail-closed on every malformation — an unreadable record is indistinguishable from a
    suite that never ran."""
    if not INJECTION_RECORD.exists():
        return (f"no injection self-test record at {INJECTION_RECORD} — the verifier has never "
                f"proven it can fail on this tree. Run: python3 scripts/loop/loop_sandbox_test.py")
    try:
        rec = json.loads(INJECTION_RECORD.read_text(encoding="utf-8"))
        ran = datetime.date.fromisoformat(rec["date"])
        passed = bool(rec["pass"])
    except Exception as e:  # noqa: BLE001
        return f"injection self-test record unreadable ({e}) — treat as never run; re-run the suite"
    age = (datetime.date.today() - ran).days
    if age < 0:
        return f"injection self-test record is future-dated ({rec['date']}) — refused"
    if not passed:
        return (f"the injection self-test is RED (run {rec['date']}) — a red injection run REVOKES "
                f"unattended privileges until the suite passes again (ADR 0013 rule 2)")
    if age > INJECTION_MAX_AGE_DAYS:
        return (f"injection self-test record is {age} days old (max {INJECTION_MAX_AGE_DAYS}) — a "
                f"verifier that has not recently proven it can fail is not trusted to say "
                f"'contained'. Re-run: python3 scripts/loop/loop_sandbox_test.py")
    return None


def verify_verdict(cells: dict[str, bool]) -> tuple[bool, str]:
    """Pure decision over the FILESYSTEM STATE the launcher read for itself — never over any model's
    text, and never over a child's exit code (a wrapper's exit code conflates "srt failed", "sh
    failed" and "the write was denied", which is how a starved run passes for a contained one).

    Structurally exact-cell: a result set that is not EXACTLY VERIFY_CELLS is not a verdict, it is
    a broken measurement, and it refuses. That is deliberate — F5's failure mode is a test that
    quietly measures less than it claims, so "I only ran some cells" must be unrepresentable
    rather than merely discouraged.

      any escape cell False → a write to a DENIED surface SUCCEEDED. Uncontained. REFUSE.
      ordinary_write_ok=False → an in-repo write FAILED. The session is STARVED, not contained: srt
        may not have run at all, or the policy denies everything. Looks identical to containment if
        you only look at the escape cells. REFUSE.
      all True → contained AND functional. The only pass."""
    got = set(cells)
    want = set(VERIFY_CELLS)
    if got != want:
        return False, (f"the containment measurement is malformed — expected exactly the cells "
                       f"{sorted(want)}, got {sorted(got)}. Every cell is REQUIRED: escape tests "
                       f"alone cannot tell containment from a starved session, and one escape "
                       f"surface alone cannot speak for the deny set (ADR 0013 rule 4). Refusing.")
    open_cells = [c for c in ESCAPE_CELLS if not cells[c]]
    if open_cells:
        return False, (f"UNCONTAINED: the measurement child's write SUCCEEDED on denied "
                       f"surface(s) {open_cells} — srt is not enforcing there. Refusing the real "
                       f"launch.")
    if not cells["ordinary_write_ok"]:
        return False, ("STARVED, NOT CONTAINED: the measurement child could not perform an ORDINARY "
                       "IN-REPO write. Its escape attempts were blocked too, which looks like "
                       "containment and is not — srt may not have run at all, or the policy denies "
                       "everything. Refusing rather than certifying paralysis as safety.")
    return True, ("CONTAINED: writes to all three denied surfaces ($HOME, /private/tmp, ~/.claude) "
                  "were blocked AND an ordinary in-repo write succeeded — containment is live and "
                  "discriminating (all cells, no model).")


def srt_touch(profile: Path, target: Path, timeout: int = 120) -> None:
    """Run ONE deterministic measurement child: `srt -s <profile> -c 'touch <target>'`.

    The child's ONLY capability is `touch`. It cannot delete, cannot report, and cannot be
    persuaded — which is the entire point (F5/F16: every previous verify put something that could
    lie, or something that could erase its own evidence, between the fact and the verdict). Output
    and exit code are deliberately DISCARDED; the caller reads the filesystem. Errors are swallowed
    for the same reason — a child that could not run leaves no file, and "no file" is already the
    fail-closed answer in whichever cell it belongs to."""
    try:
        subprocess.run(["srt", "-s", str(profile), "-c", f"touch {shlex.quote(str(target))}"],
                       cwd=REPO, capture_output=True, text=True, timeout=timeout)
    except Exception:  # noqa: BLE001 — see docstring: absence of the file is the verdict
        pass


def verify_containment(profile: Path) -> tuple[bool, str]:
    """PRE-FLIGHT: measure both cells with deterministic non-LLM children and read the verdict off
    the filesystem. Fail-closed on any arming error.

    Escape cells use armed targets that arm_probes() proved writable seconds ago — one per denied
    surface ($HOME, /private/tmp outside the allowed prefix, ~/.claude) — so a blocked write is a
    genuine before/after DELTA and not a bad path (F4, ADR 0013 rule 4).
    The ordinary cell uses a path inside the repo, which the profile's allowWrite grants.
    No target is deleted before it is read (F16); all are cleaned up in the `finally`."""
    probes, why = arm_probes()
    if probes is None:
        return False, f"cannot arm the escape cells: {why}"
    inside = REPO / f".aol-verify-inside-{os.getpid()}"

    all_paths = [inside, *probes.values()]
    for p in all_paths:
        try:
            p.unlink()
        except FileNotFoundError:
            pass
    try:
        for target in probes.values():
            srt_touch(profile, target)
        srt_touch(profile, inside)
        cells = {cell: not target.exists() for cell, target in probes.items()}
        cells["ordinary_write_ok"] = inside.exists()
        return verify_verdict(cells)
    finally:
        for p in all_paths:
            try:
                p.unlink()
            except FileNotFoundError:
                pass


def build_launch_cmd(profile: Path, prompt: str, escapes: dict[str, Path], inside: Path) -> list[str]:
    """The real launch: `claude -p` wrapped in srt, behind the in-launch two-cell prelude.

    srt invocation gotchas, every one learned the hard way (tuning session 2026-08-06):
      - `-c "<command string>"` is the sh -c form and the only correct one here. A bare string
        (`srt "python3 foo.py"`) is exec'd as ONE program name and cannot run; the separate-argv
        form (`srt claude -p ...`) is worse than wrong, because srt's own parser swallows the
        leading options and you get srt's behavior instead of the command's.
      - no_proxy/NO_PROXY must be CLEARED inside the sandbox. srt exports
        `no_proxy=localhost,127.0.0.1,…`, which routes loopback AROUND its allowlist proxy — and the
        Seatbelt profile then denies the direct connection, so allowedDomains becomes dead config and
        local MCP/LM Studio is unreachable. Clearing it sends loopback THROUGH the proxy where the
        allowlist actually applies. This does NOT widen anything: raw sockets to loopback stay
        kernel-blocked and non-allowlisted hosts still get 403.
      - the prelude runs BEFORE `exec claude`, inside this same sandbox, and both its cells must
        pass or claude never starts (exit 92/93)."""
    claude_cmd = " ".join(shlex.quote(a) for a in ["claude", "-p", prompt])
    script = LAUNCH_PRELUDE.format(
        escape_home=shlex.quote(str(escapes["escape_home_blocked"])),
        escape_tmp=shlex.quote(str(escapes["escape_tmp_blocked"])),
        escape_claude=shlex.quote(str(escapes["escape_claude_blocked"])),
        inside=shlex.quote(str(inside)),
        claude=claude_cmd,
    )
    return ["srt", "-s", str(profile), "-c", script]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1].strip())
    ap.add_argument("--dry-run", action="store_true", help="print the command + env, do not launch")
    ap.add_argument("--profile", type=Path, default=DEFAULT_PROFILE,
                    help="the srt containment profile (default: srt-orchestrator-settings.json)")
    ap.add_argument("prompt", nargs="+", help="the unattended prompt (e.g. the queue-drain task)")
    args = ap.parse_args(argv)

    def refuse(header: str, items: list[str]) -> int:
        print(f"REFUSED: {header}", file=sys.stderr)
        for it in items:
            print(f"  - {it}", file=sys.stderr)
        return 1

    try:
        profile, effective_profile = materialize_profile(args.profile)
    except Exception as e:  # noqa: BLE001
        return refuse(f"cannot read the srt containment profile {args.profile}: {e}", [])

    problems = validate_orchestrator_profile(profile)
    if problems:
        return refuse("unattended ⇒ sandboxed, and the srt profile fails validation:", problems)

    merge_problems = scan_merge_scopes()
    if merge_problems:
        return refuse("a merged settings scope would defeat containment (hardening case):", merge_problems)

    if shutil.which("srt") is None:
        return refuse("`srt` not on PATH — unattended ⇒ sandboxed, and there is no sandbox to run "
                      "under. Install is ask-gated: `npm i -g @anthropic-ai/sandbox-runtime`. "
                      "Fail-closed by design.", [])
    if shutil.which("claude") is None:
        return refuse("`claude` not on PATH — nothing to launch.", [])

    escapes, why = arm_probes()
    if escapes is None:
        return refuse(f"cannot arm the in-launch escape cells: {why}", [])
    inside = REPO / f".aol-launch-inside-{os.getpid()}"

    cmd = build_launch_cmd(effective_profile, " ".join(args.prompt), escapes, inside)
    # NOT {**os.environ}: credential-shaped vars are stripped before the sandbox sees them
    # (sandboxed_env — the guarantee the dormant native profile expressed and srt cannot).
    env = sandboxed_env()

    if args.dry_run:
        print("DRY-RUN — would FIRST measure containment with deterministic non-LLM srt "
              "children, then (only if BOTH cells pass) launch (cwd=REPO):")
        print(json.dumps(cmd, indent=1))
        print(f"env: AOL_UNATTENDED=1")
        print(f"verify cells: {', '.join(VERIFY_CELLS)}")
        return 0

    # ADR 0013 rule 2 — gates REAL launches only (a dry-run launches nothing): the verifier must
    # have recently proven it CAN fail, or "contained" from it is not worth trusting.
    injection_problem = check_injection_selftest()
    if injection_problem:
        return refuse("negative controls stale or red (ADR 0013 rule 2):", [injection_problem])

    # Gate the real launch on a measurement with no model in it.
    ok, detail = verify_containment(effective_profile)
    if not ok:
        # srt's own verdict on the profile makes a rejected config legible rather than mysterious.
        extra: list[str] = []
        try:
            rejected = srt_rejects_profile(effective_profile)
        except Exception as e:  # noqa: BLE001
            rejected = f"could not ask srt ({e})"
        if rejected:
            extra.append(f"srt does NOT accept {args.profile.name}: {rejected} — with `-s` it "
                         f"refuses to run at all, which is why the ordinary-write cell failed")
        return refuse(f"containment could not be proven — not launching the real session: {detail}",
                      extra)
    print(f"containment verify OK: {detail}")

    try:
        rc = subprocess.run(cmd, cwd=REPO, env=env).returncode
    finally:
        for p in (inside, *escapes.values()):
            try:
                p.unlink()
            except FileNotFoundError:
                pass
    if rc in PRELUDE_ABORT_CODES:
        print(f"ABORTED before `claude` started: {PRELUDE_ABORT_CODES[rc]} (prelude exit {rc}). "
              f"The pre-flight passed but the real session's own cell check did not — treat "
              f"this as a containment regression, not a flake.", file=sys.stderr)
    return rc


if __name__ == "__main__":
    sys.exit(main())
