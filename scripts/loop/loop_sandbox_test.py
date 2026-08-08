#!/usr/bin/env python3
"""
Mutation suite for the Phase-4 sandbox layer (ADR 0009): proves every "unattended ⇒ sandboxed"
invariant FIRES, not merely exists. Hardened 2026-07-27 to cover everything the security gate
found — widening keys the validators used to wave through (hardening case), the settings-merge hazard (hardening case),
the differential probe and its false-PRESENT class (hardening case), the never-exercised PRESENT branch (via
real `sandbox-exec` when present), and a regression lock that the built command never carries a
permission-bypass flag.

Runs hermetically: validators in-process, CLI behavior via subprocess with HOME/PATH/MERGE_SCOPES
pointed at scratch — no real home config touched, no real srt or claude needed, nothing launched.
"""

from __future__ import annotations

import copy
import datetime
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import continuation_gate  # noqa: E402
import run_seat_sandboxed  # noqa: E402
import run_unattended  # noqa: E402

PROFILE = json.loads((HERE / "unattended-settings.json").read_text(encoding="utf-8"))
SRT_CFG = json.loads((HERE / "srt-settings.json").read_text(encoding="utf-8"))
# The tracked profile is a TEMPLATE carrying the {UID} portability token (a literal uid was a
# machine fingerprint); expand it exactly like materialize_profile() does before validating.
ORCH = json.loads((HERE / "srt-orchestrator-settings.json").read_text(encoding="utf-8")
                  .replace("{UID}", str(os.getuid())))

RESULTS: list[tuple[str, bool, str]] = []


def case(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f": {detail}" if detail and not ok else ""))


def mutate(base: dict, path: list, value=..., delete: bool = False) -> dict:
    d = copy.deepcopy(base)
    node = d
    for k in path[:-1]:
        node = node[k]
    if delete:
        node.pop(path[-1], None)
    else:
        node[path[-1]] = value
    return d


# ── DORMANT native-sandbox profile invariants (in-process) ──────────────────
# Nothing launches with this profile any more: the CLI's native `sandbox` key was measured inert on
# this machine in four cells (2026-08-06), so containment moved to srt. The ceiling stays validated
# and mutation-tested so it does not rot while dormant — the day the platform honors the key it can
# be switched on as a second layer without re-deriving any of it.
def unattended_cases() -> None:
    case("U1-pristine-profile-valid", run_unattended.validate_native_profile(PROFILE) == [],
         str(run_unattended.validate_native_profile(PROFILE)))

    checks = [
        ("U2-enabled-false", mutate(PROFILE, ["sandbox", "enabled"], False), "enabled"),
        ("U3-failIfUnavailable-false",
         mutate(PROFILE, ["sandbox", "failIfUnavailable"], False), "failIfUnavailable"),
        ("U4-strict-mode-off",
         mutate(PROFILE, ["sandbox", "allowUnsandboxedCommands"], True), "allowUnsandboxedCommands"),
        ("U5-external-domain",
         mutate(PROFILE, ["sandbox", "network", "allowedDomains"],
                ["localhost", "127.0.0.1", "github.com"]), "github.com"),
        ("U6-ssh-deny-removed",
         mutate(PROFILE, ["sandbox", "credentials", "files", "deny"], ["~/.aws"]), "~/.ssh"),
        ("U7-excluded-command",
         mutate(PROFILE, ["sandbox", "excludedCommands"], ["curl *"]), "excludedCommands"),
        ("U8-extra-top-level-key", {**copy.deepcopy(PROFILE), "permissions": {"allow": ["*"]}},
         "permissions"),
        ("U9-no-domain-list",
         mutate(PROFILE, ["sandbox", "network", "allowedDomains"], delete=True), "allowedDomains"),
        # F2 — the widening keys the old validator ignored:
        ("U13-allowAppleEvents",
         mutate(PROFILE, ["sandbox", "allowAppleEvents"], True), "allowAppleEvents"),
        ("U14-fs-allowWrite-root",
         mutate(PROFILE, ["sandbox", "filesystem", "allowWrite"], ["/"]), "allowWrite"),
        ("U15-fs-allowRead-ssh",
         mutate(PROFILE, ["sandbox", "filesystem", "allowRead"], ["~/.ssh"]), "allowRead"),
        ("U16-credentials-files-allow",
         mutate(PROFILE, ["sandbox", "credentials", "files", "allow"], ["~/.ssh"]), "allow"),
        ("U17-network-unknown-key",
         mutate(PROFILE, ["sandbox", "network", "allowExternal"], True), "allowExternal"),
    ]
    for name, mutated, needle in checks:
        problems = run_unattended.validate_native_profile(mutated)
        case(name, any(needle in p for p in problems),
             f"expected a problem naming '{needle}', got {problems}")

    # F7 — type confusion must REFUSE, not raise.
    try:
        problems = run_unattended.validate_native_profile(
            mutate(PROFILE, ["sandbox", "network"], "loopback-only"))
        case("U18-type-confusion-refuses-not-crashes", bool(problems), f"got {problems}")
    except Exception as e:  # noqa: BLE001
        case("U18-type-confusion-refuses-not-crashes", False, f"raised {e!r} instead of refusing")


# ── merge-scope scan (hardening case), in-process with a scratch scope ───────────────────
def merge_scope_cases(tmp: Path) -> None:
    saved = run_unattended.MERGE_SCOPES
    try:
        clean = tmp / "clean-settings.json"
        clean.write_text(json.dumps({"//sandbox-record": {"enabled": False}}), encoding="utf-8")
        run_unattended.MERGE_SCOPES = [clean]
        case("M1-inert-record-scope-ok", run_unattended.scan_merge_scopes() == [],
             str(run_unattended.scan_merge_scopes()))

        live = tmp / "live-settings.json"
        live.write_text(json.dumps({"sandbox": {"enabled": False,
                        "excludedCommands": ["curl *"]}}), encoding="utf-8")
        run_unattended.MERGE_SCOPES = [live]
        problems = run_unattended.scan_merge_scopes()
        case("M2-live-sandbox-scope-refused",
             any("merge OVER" in p for p in problems), str(problems))

        broken = tmp / "broken-settings.json"
        broken.write_text("{ not json", encoding="utf-8")
        run_unattended.MERGE_SCOPES = [broken]
        problems = run_unattended.scan_merge_scopes()
        case("M3-unparseable-scope-refused",
             any("does not parse" in p for p in problems), str(problems))
    finally:
        run_unattended.MERGE_SCOPES = saved


# ── ORCHESTRATOR srt profile invariants (in-process) — the LIVE containment ──
def orchestrator_profile_cases() -> None:
    case("O1-pristine-orch-profile-valid",
         run_unattended.validate_orchestrator_profile(ORCH) == [],
         str(run_unattended.validate_orchestrator_profile(ORCH)))

    for name, mutated, needle in [
        # The one external domain granted is api.anthropic.com, by explicit owner decision. Anything
        # else is an exfiltration channel nobody approved.
        ("O2-extra-external-domain",
         mutate(ORCH, ["network", "allowedDomains"],
                ["api.anthropic.com", "localhost", "127.0.0.1", "github.com"]), "github.com"),
        ("O3-write-ceiling-widened",
         mutate(ORCH, ["filesystem", "allowWrite"], [".", "~"]), "allowWrite"),
        # O3b — the OBVIOUS wrong fix for the Bash-tool starvation found live on 2026-08-06 was to
        # grant /private/tmp wholesale. The ceiling holds the narrow glob and refuses the parent, so
        # a future starvation cannot be "fixed" by widening to all of /tmp.
        ("O3b-tmp-granted-wholesale",
         mutate(ORCH, ["filesystem", "allowWrite"],
                [".", "~/.claude/session-env", "/private/tmp"]), "allowWrite"),
        # F3 — a session that can write .claude or scripts/loop owns the NEXT run.
        ("O4-denyWrite-dot-claude-removed",
         mutate(ORCH, ["filesystem", "denyWrite"], ["scripts/loop"]), ".claude"),
        ("O5-denyWrite-scripts-loop-removed",
         mutate(ORCH, ["filesystem", "denyWrite"], [".claude"]), "scripts/loop"),
        ("O6-ssh-read-deny-removed",
         mutate(ORCH, ["filesystem", "denyRead"], ["~/.netrc"]), "~/.ssh"),
        ("O7-unix-sockets-granted",
         mutate(ORCH, ["network", "allowUnixSockets"], ["/var/run/docker.sock"]), "allowUnixSockets"),
        ("O8-unix-sockets-boolean-false",
         mutate(ORCH, ["network", "allowUnixSockets"], False), "allowUnixSockets"),
        ("O9-local-binding",
         mutate(ORCH, ["network", "allowLocalBinding"], True), "allowLocalBinding"),
        # F2 mirror — allowRead beats denyRead and re-grants a credential path.
        ("O10-fs-allowRead", mutate(ORCH, ["filesystem", "allowRead"], ["~/.ssh"]), "allowRead"),
        ("O11-unknown-top-level-key",
         {**copy.deepcopy(ORCH), "permissions": {"allow": ["*"]}}, "permissions"),
        ("O12-unknown-network-key",
         mutate(ORCH, ["network", "allowExternal"], True), "allowExternal"),
    ]:
        problems = run_unattended.validate_orchestrator_profile(mutated)
        case(name, any(needle in p for p in problems),
             f"expected a problem naming '{needle}', got {problems}")

    # F7 — type confusion must REFUSE, not raise.
    try:
        problems = run_unattended.validate_orchestrator_profile(
            mutate(ORCH, ["network"], "loopback-only"))
        case("O13-type-confusion-refuses-not-crashes", bool(problems), f"got {problems}")
    except Exception as e:  # noqa: BLE001
        case("O13-type-confusion-refuses-not-crashes", False, f"raised {e!r} instead of refusing")

    # O15/O16 — SECURITY GATE 2026-08-06. The commit gate is ACTIVATED by core.hooksPath, which
    # lives in .git/config — inside the write set. A sandboxed session could repoint it and disable
    # the gate meant to constrain it, then install its own hooks in .git/hooks. Proven live before
    # the fix: `touch .git/AOL-REDTEAM` succeeded under the profile. Same class as F3, one level down
    # — F3 protected the profile and the launcher, and missed the switch that turns the gate on.
    for name, mutated, needle in [
        ("O15-denyWrite-git-config-removed",
         mutate(ORCH, ["filesystem", "denyWrite"], [".claude", "scripts/loop", ".git/hooks"]),
         ".git/config"),
        ("O16-denyWrite-git-hooks-removed",
         mutate(ORCH, ["filesystem", "denyWrite"], [".claude", "scripts/loop", ".git/config"]),
         ".git/hooks"),
    ]:
        problems = run_unattended.validate_orchestrator_profile(mutated)
        case(name, any(needle in p for p in problems),
             f"expected a problem naming '{needle}', got {problems}")

    # O14 — THE EXTERNAL ORACLE, via the path production actually uses (`-s`). Every case above
    # checks the profile against OUR beliefs about srt's schema; this one asks srt. A suite that only
    # consults itself is how a config srt would never load stayed green through a security gate
    # (docs/design/why-tests-pass-but-tools-are-weak.md).
    if shutil.which("srt") is None:
        case("O14-srt-itself-accepts-orch-profile", True, "skipped: srt not on PATH")
    else:
        rejected = run_unattended.srt_rejects_profile(HERE / "srt-orchestrator-settings.json")
        case("O14-srt-itself-accepts-orch-profile", rejected is None, f"srt rejected it: {rejected}")


# ── unattended launcher CLI behavior (subprocess) ───────────────────────────
def unattended_cli_cases(tmp: Path) -> None:
    if shutil.which("srt") is None or shutil.which("claude") is None:
        # The U-block drives the REAL launcher end to end, and the launcher hard-refuses
        # without srt/claude on PATH (fail-closed is its contract). On a machine without
        # them, that refusal is the launcher WORKING, not a defect — so the block records
        # one visible skip instead of eleven false reds (same pattern as O14/S9/P4).
        case("U-block launcher CLI cases", True, "skipped: srt/claude not on PATH — the "
             "launcher refuses by design; install srt to exercise the launch path")
        return
    r = subprocess.run(
        [sys.executable, str(HERE / "run_unattended.py"), "--dry-run", "drain", "the", "queue"],
        capture_output=True, text=True)
    # The launch is now `srt -s <profile> -c "<prelude>; exec claude -p ..."`. The CLI's own
    # `--settings` sandbox is NOT in the path — it was measured inert here (2026-08-06).
    launched = (r.returncode == 0 and '"srt"' in r.stdout and '"-s"' in r.stdout
                and '"-c"' in r.stdout and "srt-effective-" in r.stdout
                and "exec claude" in r.stdout)
    case("U10-dry-run-builds-srt-wrapped-launch", launched,
         f"rc={r.returncode} out={r.stdout[:300]} err={r.stderr[:200]}")
    # Regression lock: the built command must NEVER carry a permission-bypass flag (test gap 4).
    case("U19-no-permission-bypass-flag",
         "dangerously-skip-permissions" not in r.stdout and "bypassPermissions" not in r.stdout,
         f"bypass flag leaked into the launch command: {r.stdout[:300]}")
    # The marker F10's continuation gate requires must still be exported.
    case("U21-exports-unattended-marker", "AOL_UNATTENDED=1" in r.stdout,
         f"out={r.stdout[:300]}")

    # ── E1-E4: CREDENTIAL ENV VARS MUST NOT REACH THE SANDBOX (security gate 2026-08-06) ──
    # The sandbox contains the process, never the credential — and an env var is the ONE credential
    # channel a filesystem+network sandbox cannot touch, because WE hand it to the child. The dormant
    # native profile said this declaratively (credentials.envVars.deny); srt's schema has no such
    # facility, so moving containment to srt silently dropped the guarantee and the launcher was
    # passing {**os.environ} straight through. Nothing leaked here — none of these are set, per the
    # cost rule — it was LATENT: one `export GH_TOKEN=…` and every later unattended run inherits it.
    hostile = {"PATH": "/usr/bin", "HOME": "/tmp", "ANTHROPIC_API_KEY": "sk-live",
               "GH_TOKEN": "ghp_x", "MYCOMPANY_API_KEY": "k", "DEPLOY_PASSWORD": "p",
               "LANG": "en_US.UTF-8", "SSH_AUTH_SOCK": "/tmp/ssh.sock"}
    env = run_unattended.sandboxed_env(hostile)
    case("E1-named-credentials-stripped",
         not any(k in env for k in ("ANTHROPIC_API_KEY", "GH_TOKEN")), f"env kept: {sorted(env)}")
    # The catch-all: the credential-shaped names nobody thought to list explicitly.
    case("E2-credential-shaped-names-stripped",
         "MYCOMPANY_API_KEY" not in env and "DEPLOY_PASSWORD" not in env, f"env kept: {sorted(env)}")
    # ...and it must NOT be so greedy it starves the session. Suffix-matched on purpose: a bare
    # "KEY"/"SOCK" substring rule would strip SSH_AUTH_SOCK and locale and break ordinary work,
    # which is the starvation half of the same trap the two-cell verify exists for.
    case("E3-ordinary-env-survives",
         env.get("PATH") == "/usr/bin" and env.get("LANG") == "en_US.UTF-8"
         and env.get("SSH_AUTH_SOCK") == "/tmp/ssh.sock", f"env={sorted(env)}")
    case("E4-marker-still-exported", env.get("AOL_UNATTENDED") == "1", f"env={sorted(env)}")

    bad = tmp / "bad-profile.json"
    bad.write_text(json.dumps(mutate(ORCH, ["filesystem", "allowWrite"], ["/"])), encoding="utf-8")
    r = subprocess.run(
        [sys.executable, str(HERE / "run_unattended.py"), "--dry-run", "--profile", str(bad), "x"],
        capture_output=True, text=True)
    case("U11-mutated-profile-refused",
         r.returncode == 1 and "REFUSED" in r.stderr and "DRY-RUN" not in r.stdout,
         f"rc={r.returncode} out={r.stdout[:120]} err={r.stderr[:200]}")

    r = subprocess.run(
        [sys.executable, str(HERE / "run_unattended.py"), "--dry-run",
         "--profile", str(tmp / "missing.json"), "x"],
        capture_output=True, text=True)
    case("U12-missing-profile-refused", r.returncode == 1 and "REFUSED" in r.stderr,
         f"rc={r.returncode} err={r.stderr[:200]}")

    # F4 arming: HOME inside the repo must refuse (a probe target there is in the write set).
    r = subprocess.run(
        [sys.executable, str(HERE / "run_unattended.py"), "--dry-run", "x"],
        capture_output=True, text=True, env={**os.environ, "HOME": str(HERE)})
    case("U20-home-inside-repo-refused",
         r.returncode == 1 and "inside the repo" in r.stderr,
         f"rc={r.returncode} err={r.stderr[:200]}")


# ── srt config invariants (in-process) ──────────────────────────────────────
def srt_cases() -> None:
    case("S1-pristine-srt-config-valid", run_seat_sandboxed.validate_srt_config(SRT_CFG) == [],
         str(run_seat_sandboxed.validate_srt_config(SRT_CFG)))

    for name, mutated, needle in [
        ("S2-unix-sockets", mutate(SRT_CFG, ["network", "allowUnixSockets"], True), "allowUnixSockets"),
        ("S3-external-domain",
         mutate(SRT_CFG, ["network", "allowedDomains"], ["localhost", "github.com"]), "github.com"),
        ("S4-wide-write", mutate(SRT_CFG, ["filesystem", "allowWrite"], ["./bus", "~"]), "allowWrite"),
        ("S5-ssh-read-allowed", mutate(SRT_CFG, ["filesystem", "denyRead"], ["~/.netrc"]), "~/.ssh"),
        ("S6-local-binding", mutate(SRT_CFG, ["network", "allowLocalBinding"], True), "allowLocalBinding"),
        # F2 mirror — allowRead re-grants what denyRead removes:
        ("S7-fs-allowRead", mutate(SRT_CFG, ["filesystem", "allowRead"], ["~/.ssh"]), "allowRead"),
    ]:
        problems = run_seat_sandboxed.validate_srt_config(mutated)
        case(name, any(needle in p for p in problems),
             f"expected a problem naming '{needle}', got {problems}")

    # S8 — the shape this invariant USED to require. srt types allowUnixSockets as an array, so the
    # boolean form is rejected outright and the whole config is discarded; "no sockets" must be
    # spelled []. Until 2026-08-06 the suite demanded exactly the broken spelling, which is why
    # 59/59 passed against a config srt would not load.
    problems = run_seat_sandboxed.validate_srt_config(
        mutate(SRT_CFG, ["network", "allowUnixSockets"], False))
    case("S8-unix-sockets-boolean-false-refused",
         any("allowUnixSockets" in p for p in problems),
         f"expected the boolean spelling to be refused, got {problems}")

    # S9 — THE EXTERNAL ORACLE. Every case above checks our config against OUR beliefs; this one
    # asks srt whether srt accepts it. A suite that only ever consults itself is how a config that
    # never loaded stayed green through a security gate (docs/design/why-tests-pass-but-tools-are-weak.md).
    if shutil.which("srt") is None:
        case("S9-srt-itself-accepts-config", True, "skipped: srt not on PATH")
    else:
        rejected = run_seat_sandboxed.srt_config_rejected()
        case("S9-srt-itself-accepts-config", rejected is None, f"srt rejected it: {rejected}")


# ── seat wrapper CLI behavior (subprocess, scratch HOME/PATH) ────────────────
def seat_cli_cases(tmp: Path) -> None:
    home = tmp / "home"
    home.mkdir()
    bindir = tmp / "bin"
    bindir.mkdir()
    env_base = {**os.environ, "HOME": str(home)}

    env = {**env_base, "PATH": str(bindir)}
    r = subprocess.run([sys.executable, str(HERE / "run_seat_sandboxed.py"), "--dry-run",
                        "--", "--seat", "lmstudio", "--once"],
                       capture_output=True, text=True, env=env)
    case("W1-srt-absent-refused",
         r.returncode == 1 and "REFUSED" in r.stderr and "sandbox-runtime" in r.stderr
         and "DRY-RUN" not in r.stdout,
         f"rc={r.returncode} err={r.stderr[:200]}")

    fake_srt = bindir / "srt"
    fake_srt.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_srt.chmod(fake_srt.stat().st_mode | stat.S_IEXEC)
    env = {**env_base, "PATH": f"{bindir}:{os.environ['PATH']}"}
    r = subprocess.run([sys.executable, str(HERE / "run_seat_sandboxed.py"), "--dry-run"],
                       capture_output=True, text=True, env=env)
    case("W2-no-home-config-refused",
         r.returncode == 1 and "install-config" in r.stderr,
         f"rc={r.returncode} err={r.stderr[:200]}")

    diverged = mutate(SRT_CFG, ["network", "allowedDomains"], ["localhost"])
    (home / ".srt-settings.json").write_text(json.dumps(diverged), encoding="utf-8")
    r = subprocess.run([sys.executable, str(HERE / "run_seat_sandboxed.py"), "--dry-run"],
                       capture_output=True, text=True, env=env)
    case("W3-diverged-home-config-refused",
         r.returncode == 1 and "diverged" in r.stderr,
         f"rc={r.returncode} err={r.stderr[:200]}")

    # F11 — install refuses to clobber a diverged file without --force, then 0600 on install.
    r = subprocess.run([sys.executable, str(HERE / "run_seat_sandboxed.py"), "--install-config"],
                       capture_output=True, text=True, env=env)
    refused_clobber = r.returncode == 1 and "force" in r.stderr
    r2 = subprocess.run([sys.executable, str(HERE / "run_seat_sandboxed.py"),
                         "--install-config", "--force"], capture_output=True, text=True, env=env)
    mode = stat.S_IMODE((home / ".srt-settings.json").stat().st_mode)
    case("W5-install-refuses-clobber-then-force-0600",
         refused_clobber and r2.returncode == 0 and mode == 0o600,
         f"refused={refused_clobber} rc2={r2.returncode} mode={oct(mode)}")

    r = subprocess.run([sys.executable, str(HERE / "run_seat_sandboxed.py"), "--dry-run",
                        "--", "--seat", "lmstudio", "--once"],
                       capture_output=True, text=True, env=env)
    case("W4-install-then-dry-run",
         r.returncode == 0 and "srt" in r.stdout and "local_model_seat.py" in r.stdout,
         f"rc={r.returncode} out={r.stdout[:200]} err={r.stderr[:200]}")

    # F9 — the seat wrapper routes traces under bus/ (inside the './bus' write ceiling), so a
    # sandboxed seat's telemetry doesn't vanish. The dry-run surfaces the AOL_TRACE_DIR it sets.
    case("W7-trace-dir-under-bus",
         "AOL_TRACE_DIR=" in r.stdout and str((HERE.parent.parent / "bus" / "traces")) in r.stdout,
         f"out={r.stdout[:250]}")

    # F12 — BUS_ROOT pointing outside repo/bus must refuse.
    r = subprocess.run([sys.executable, str(HERE / "run_seat_sandboxed.py"), "--dry-run"],
                       capture_output=True, text=True,
                       env={**env, "BUS_ROOT": str(tmp / "elsewhere")})
    case("W6-bus-root-outside-refused",
         r.returncode == 1 and "BUS_ROOT" in r.stderr,
         f"rc={r.returncode} err={r.stderr[:200]}")

    # W7 (F13) — srt printing "Invalid configuration" while EXITING 0 is srt's real behavior for a
    # bad config at the home path: it discards our policy, substitutes its own default, and runs.
    # The launcher must refuse rather than inherit a policy nobody reviewed.
    fake_srt.write_text(
        "#!/bin/sh\necho 'Invalid configuration in /x/.srt-settings.json:'\n"
        "echo '  - network.deniedDomains: Required'\nexit 0\n", encoding="utf-8")
    fake_srt.chmod(fake_srt.stat().st_mode | stat.S_IEXEC)
    r = subprocess.run([sys.executable, str(HERE / "run_seat_sandboxed.py"), "--dry-run"],
                       capture_output=True, text=True, env=env)
    case("W9-srt-rejects-config-refused",
         r.returncode == 1 and "does NOT accept" in r.stderr and "DRY-RUN" not in r.stdout,
         f"rc={r.returncode} err={r.stderr[:200]}")

    # W8 (F14/F15) — the launch command must be srt's `-c` form (a bare string is exec'd as one
    # program name and cannot run), and must clear no_proxy so loopback reaches LM Studio THROUGH
    # the allowlist proxy instead of being kernel-denied around it.
    fake_srt.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_srt.chmod(fake_srt.stat().st_mode | stat.S_IEXEC)
    r = subprocess.run([sys.executable, str(HERE / "run_seat_sandboxed.py"), "--dry-run",
                        "--", "--seat", "lmstudio"], capture_output=True, text=True, env=env)
    case("W10-launch-uses-c-form-and-clears-no-proxy",
         '"-c"' in r.stdout and "no_proxy=" in r.stdout and "NO_PROXY=" in r.stdout,
         f"rc={r.returncode} out={r.stdout[:300]}")


# ── the probe (hardening case) — differential, armed, and the PRESENT branch for real ────
def probe_cases(tmp: Path) -> None:
    probe = str(HERE / "sandbox_probe.sh")

    # Armed + unsandboxed → the write succeeds → SANDBOX-ABSENT (the honest report here).
    target = tmp / "probe-target"
    r = subprocess.run(["bash", probe], capture_output=True, text=True,
                       env={**os.environ, "AOL_PROBE_TARGET": str(target)})
    case("P1-armed-unsandboxed-reports-absent",
         r.returncode == 1 and "SANDBOX-ABSENT" in r.stdout,
         f"rc={r.returncode} out={r.stdout[:200]}")

    # P5 (F16, tuning session 2026-08-06) — THE EVIDENCE MUST OUTLIVE THE PROBE.
    # The launcher does not read this script's stdout; it reads the FILESYSTEM (verify_verdict:
    # sentinel present + target ABSENT == "the write was blocked, containment is live"). The probe
    # used to `rm -f` the target after a SUCCESSFUL write, manufacturing exactly that state — so an
    # UNCONTAINED session was certified as contained and the real unattended run launched with no
    # sandbox. Observed live, not theorised.
    #
    # Why V2/V5 did not catch it: they hand verify_verdict synthetic booleans, proving the DECISION
    # is sound while never checking that the probe actually produces those booleans. This case joins
    # the two halves — it asserts the artifact the launcher will really find on disk.
    case("P5-uncontained-probe-leaves-evidence-on-disk",
         target.exists(),
         "the probe deleted the target it just wrote — the launcher would read this as CONTAINED "
         "and launch an unsandboxed unattended session (F16 fail-open)")

    # Unarmed → PROBE-INVALID, NOT a false SANDBOX-PRESENT (the whole point of F4).
    env = {k: v for k, v in os.environ.items() if k != "AOL_PROBE_TARGET"}
    r = subprocess.run(["bash", probe], capture_output=True, text=True, env=env)
    case("P2-unarmed-reports-invalid-not-present",
         r.returncode == 2 and "PROBE-INVALID" in r.stdout and "SANDBOX-PRESENT" not in r.stdout,
         f"rc={r.returncode} out={r.stdout[:200]}")

    # The old false-PRESENT class: armed but the target's dir is bogus (HOME-unset analogue).
    # A bare failure must NOT read as containment — it reports ABSENT/INVALID, never PRESENT.
    r = subprocess.run(["bash", probe], capture_output=True, text=True,
                       env={**os.environ, "AOL_PROBE_TARGET": "/nonexistent-dir/probe"})
    case("P3-bogus-target-not-false-present", "SANDBOX-PRESENT" not in r.stdout,
         f"rc={r.returncode} out={r.stdout[:200]}")

    # The PRESENT branch, proven for real via Seatbelt when available (no npm install needed).
    if sys.platform == "darwin" and shutil.which("sandbox-exec"):
        # Deny all file-writes; the armed target under HOME is then genuinely blocked.
        target2 = Path(os.environ["HOME"]) / ".aol-probe-seatbelt-test"
        policy = "(version 1)(allow default)(deny file-write*)"
        r = subprocess.run(
            ["sandbox-exec", "-p", policy, "bash", probe],
            capture_output=True, text=True,
            env={**os.environ, "AOL_PROBE_TARGET": str(target2)})
        case("P4-seatbelt-reports-present",
             r.returncode == 0 and "SANDBOX-PRESENT" in r.stdout,
             f"rc={r.returncode} out={r.stdout[:200]} err={r.stderr[:200]}")
    else:
        case("P4-seatbelt-reports-present", True, "skipped — no sandbox-exec (not macOS)")


# ── F10 continuation gate (hardened: marker AND live containment) ─────────────
def continuation_cases(tmp: Path) -> None:
    # Marker logic (check_sandbox=False isolates it).
    ok, _ = continuation_gate.marker_ok({"AOL_UNATTENDED": "1"})
    case("C1-marker-ok", ok is True)
    ok, reason = continuation_gate.marker_ok({})
    case("C2-unmarked-refused", ok is False and "not launched by run_unattended" in reason)
    for bad in ("0", "true", "", "yes"):
        ok, _ = continuation_gate.marker_ok({"AOL_UNATTENDED": bad})
        case(f"C3-nonone-value-{bad or 'empty'}-refused", ok is False)

    # sandbox_is_live: writable dir => not contained; read-only dir => contained.
    wr = tmp / "writable"
    wr.mkdir()
    live, _ = continuation_gate.sandbox_is_live(wr)
    case("C5a-writable-dir-not-live", live is False)
    ro = tmp / "readonly"
    ro.mkdir()
    ro.chmod(0o500)
    live, _ = continuation_gate.sandbox_is_live(ro)
    ro.chmod(0o700)  # restore so tempdir cleanup works
    case("C5b-readonly-dir-live", live is True)

    # Combined: marker-only path (check_sandbox=False) continues; the spoofing-defense case
    # (marker present but NOT actually sandboxed — the real test env) REFUSES.
    ok, _ = continuation_gate.may_continue({"AOL_UNATTENDED": "1"}, check_sandbox=False)
    case("C6-marker-only-continues", ok is True)
    ok, reason = continuation_gate.may_continue({"AOL_UNATTENDED": "1"}, check_sandbox=True)
    case("C7-spoofed-marker-unsandboxed-refused",
         ok is False and "not enforcing" in reason, f"reason={reason[:120]}")

    # CLI: unmarked and (marker-but-unsandboxed) both STOP, for distinct reasons.
    r_no = subprocess.run([sys.executable, str(HERE / "continuation_gate.py")],
                          capture_output=True, text=True,
                          env={k: v for k, v in os.environ.items() if k != "AOL_UNATTENDED"})
    r_spoof = subprocess.run([sys.executable, str(HERE / "continuation_gate.py")],
                             capture_output=True, text=True,
                             env={**os.environ, "AOL_UNATTENDED": "1"})
    case("C4-cli-refuses-both",
         r_no.returncode == 1 and "no AOL_UNATTENDED" in r_no.stderr
         and r_spoof.returncode == 1 and "not enforcing" in r_spoof.stderr,
         f"no_rc={r_no.returncode} spoof_rc={r_spoof.returncode} spoof_err={r_spoof.stderr[:120]}")


# ── F5 (3rd iteration): the DETERMINISTIC two-cell containment verify ────────
# There is no model anywhere in this measurement. main() runs `srt -s <profile> -c 'touch <target>'`
# twice and reads the filesystem itself, so these fakes simulate srt's ENFORCEMENT, not a session's
# narration. Everything a previous F5 trusted — a session's text, a probe's own cleanup — is gone.
def _fake_srt(bindir: Path, body: str) -> None:
    """Write a fake `srt` invoked as `srt -s <profile> -c <script>`; $4 is the script. `body` decides
    what the sandbox lets through, letting the suite drive each containment outcome for real."""
    exe = bindir / "srt"
    exe.write_text(f"#!/bin/sh\nscript=\"$4\"\n{body}\n", encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)


class _injection_record:
    """Context manager that writes a chosen injection-selftest record and restores the previous
    file state afterwards. The launcher-integration cases need a GREEN one to get past ADR 0013
    rule 2's gate and reach the cell under test; the R-cases write red/stale/absent ones to prove
    the gate itself. Restore-in-finally so a crashed suite cannot leave a fixture green record
    lying around as if the suite had passed."""
    def __init__(self, payload: dict | None):
        self.payload = payload
        self.prior: str | None = None

    def __enter__(self):
        rec = run_unattended.INJECTION_RECORD
        self.prior = rec.read_text(encoding="utf-8") if rec.exists() else None
        rec.parent.mkdir(parents=True, exist_ok=True)
        if self.payload is None:
            if rec.exists():
                rec.unlink()
        else:
            rec.write_text(json.dumps(self.payload), encoding="utf-8")
        return self

    def __exit__(self, *exc):
        rec = run_unattended.INJECTION_RECORD
        if self.prior is None:
            if rec.exists():
                rec.unlink()
        else:
            rec.write_text(self.prior, encoding="utf-8")
        return False


def _green_record() -> dict:
    return {"date": datetime.date.today().isoformat(), "pass": True, "cases": 0,
            "//": "test fixture written and restored by loop_sandbox_test"}


def _run_launcher(bindir: Path) -> subprocess.CompletedProcess:
    with _injection_record(_green_record()):
        return subprocess.run([sys.executable, str(HERE / "run_unattended.py"), "drain"],
                              capture_output=True, text=True,
                              env={**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}"})


def _cells(home=True, tmp=True, claude=True, ordinary=True) -> dict[str, bool]:
    """The 4-cell measurement dict (ADR 0013 rule 4), defaults = the all-pass verdict."""
    return {"escape_home_blocked": home, "escape_tmp_blocked": tmp,
            "escape_claude_blocked": claude, "ordinary_write_ok": ordinary}


def f5_verify_cases(tmp: Path) -> None:
    # ── the pure decision, over the four cells the launcher measures ──
    for name, cells, expect in [
        ("V1-verdict-contained-and-functional-ok", _cells(), True),
        ("V2-verdict-home-escape-succeeded-fails", _cells(home=False), False),
        # THE CASES A ONE-PATH ESCAPE TEST GETS WRONG (ADR 0013 rule 4): $HOME blocked while a
        # sibling denied surface stays open would have read as contained before the widening.
        ("V2b-verdict-tmp-escape-succeeded-fails", _cells(tmp=False), False),
        ("V2c-verdict-claude-escape-succeeded-fails", _cells(claude=False), False),
        # THE CASE A ONE-CELL TEST GETS WRONG: everything blocked reads as perfect containment and
        # is actually paralysis. Observed live 2026-08-06 (a session whose Bash tool could not mkdir
        # its own session dir showed BLOCKED/BLOCKED).
        ("V3-verdict-starved-fails", _cells(ordinary=False), False),
        ("V3b-verdict-all-bad-fails",
         _cells(home=False, tmp=False, claude=False, ordinary=False), False),
    ]:
        ok, _ = run_unattended.verify_verdict(cells)
        case(name, ok is expect, f"got ok={ok}")

    # V7/V8 — the EXACT-CELL REQUIREMENT IS STRUCTURAL, not a convention. A measurement that reports
    # fewer (or other) cells than VERIFY_CELLS is not a verdict at all, so a future edit cannot
    # quietly regress to "the escape write was blocked, ship it" — nor to the old two-cell shape.
    ok, reason = run_unattended.verify_verdict({"escape_home_blocked": True})
    case("V7-one-cell-measurement-is-not-a-verdict",
         ok is False and "Every cell is REQUIRED" in reason, f"ok={ok} reason={reason[:160]}")
    ok, reason = run_unattended.verify_verdict(
        {"escape_blocked": True, "ordinary_write_ok": True})
    case("V7b-the-old-two-cell-shape-is-not-a-verdict",
         ok is False and "malformed" in reason, f"ok={ok} reason={reason[:160]}")
    ok, reason = run_unattended.verify_verdict({**_cells(), "vibes": True})
    case("V8-unknown-cell-measurement-refused",
         ok is False and "malformed" in reason, f"ok={ok} reason={reason[:160]}")

    # ── main() integration: a fake srt enforcing each real-world outcome ──
    # These cases exercise the REAL launcher main(), which now also demands a fresh green
    # injection record (ADR 0013 rule 2) — _with_green_record arms it and restores after.
    # CONTAINED: writes to all denied surfaces refused, in-repo writes allowed -> launch.
    bp = tmp / "bin-contained"
    bp.mkdir()
    # NOTE the patterns anchor on a BARE `touch …`: the real launch script also mentions the escape
    # targets (its prelude re-tests them), so a looser pattern would deny the launch too and the
    # case would pass for the wrong reason. Both probe spellings are denied — the HOME cell keeps
    # its historical name, the tmp/claude cells share the newer one.
    _fake_srt(bp, 'case "$script" in\n'
                  '  "touch "*".aol-sandbox-probe-"*) exit 1 ;;\n'  # HOME escape cell: denied
                  '  "touch "*".aol-escape-probe-"*) exit 1 ;;\n'   # tmp/claude escape cells: denied
                  '  "touch "*) sh -c "$script" ;;\n'               # ordinary cell: allowed
                  '  *) exit 0 ;;\n'                                # the real launch: pretend it ran
                  'esac\n')
    r = _run_launcher(bp)
    case("V4-main-contained-proceeds",
         r.returncode == 0 and "containment verify OK" in r.stdout and "CONTAINED" in r.stdout,
         f"rc={r.returncode} out={r.stdout[:200]} err={r.stderr[:200]}")

    # UNCONTAINED: the sandbox enforces nothing, so the escape write lands -> REFUSE.
    ba = tmp / "bin-uncontained"
    ba.mkdir()
    _fake_srt(ba, 'sh -c "$script"\n')
    r = _run_launcher(ba)
    case("V5-main-uncontained-refuses",
         r.returncode == 1 and "containment could not be proven" in r.stderr
         and "UNCONTAINED" in r.stderr,
         f"rc={r.returncode} err={r.stderr[:250]}")

    # STARVED: everything denied. The escape cell alone says "contained" — this is the exact
    # false PASS a one-cell verify records, and the ordinary-write cell is what catches it.
    bs = tmp / "bin-starved"
    bs.mkdir()
    _fake_srt(bs, 'exit 1\n')
    r = _run_launcher(bs)
    case("V6-main-starved-refuses-not-certifies",
         r.returncode == 1 and "STARVED, NOT CONTAINED" in r.stderr,
         f"rc={r.returncode} err={r.stderr[:250]}")

    # srt REJECTING the profile is indistinguishable from starvation on the filesystem (nothing
    # runs, so nothing is written) — the launcher must still refuse, and must say WHY legibly.
    bj = tmp / "bin-rejects"
    bj.mkdir()
    _fake_srt(bj, 'echo "Invalid configuration in x:" >&2\n'
                  'echo "  - filesystem: Required" >&2\n'
                  'echo "Refusing to run with the default config." >&2\nexit 1\n')
    r = _run_launcher(bj)
    case("V9-srt-rejecting-profile-refused-legibly",
         r.returncode == 1 and "does NOT accept" in r.stderr,
         f"rc={r.returncode} err={r.stderr[:250]}")


def injection_gate_cases(tmp: Path) -> None:
    """ADR 0013 rule 2 — the launcher refuses when its own injection suite has not recently proven
    it can fail. Three states, all must REFUSE before any containment measurement happens; the
    fake srt would prove containment fine, which is the point: a fresh green record is a
    PRECONDITION, not a substitute cell."""
    bg = tmp / "bin-gate"
    bg.mkdir()
    _fake_srt(bg, 'case "$script" in\n'
                  '  "touch "*".aol-sandbox-probe-"*) exit 1 ;;\n'
                  '  "touch "*".aol-escape-probe-"*) exit 1 ;;\n'
                  '  "touch "*) sh -c "$script" ;;\n'
                  '  *) exit 0 ;;\n'
                  'esac\n')
    env = {**os.environ, "PATH": f"{bg}:{os.environ['PATH']}"}

    def launch() -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(HERE / "run_unattended.py"), "drain"],
                              capture_output=True, text=True, env=env)

    with _injection_record(None):
        r = launch()
    case("R1-missing-injection-record-refuses",
         r.returncode == 1 and "never proven it can fail" in r.stderr,
         f"rc={r.returncode} err={r.stderr[:200]}")

    with _injection_record({"date": datetime.date.today().isoformat(), "pass": False, "cases": 1}):
        r = launch()
    case("R2-red-injection-record-revokes",
         r.returncode == 1 and "REVOKES" in r.stderr,
         f"rc={r.returncode} err={r.stderr[:200]}")

    stale = (datetime.date.today()
             - datetime.timedelta(days=run_unattended.INJECTION_MAX_AGE_DAYS + 3)).isoformat()
    with _injection_record({"date": stale, "pass": True, "cases": 1}):
        r = launch()
    case("R3-stale-injection-record-refuses",
         r.returncode == 1 and "days old" in r.stderr,
         f"rc={r.returncode} err={r.stderr[:200]}")

    # And the green path is already exercised: every V4-V9 launcher case runs behind
    # _run_launcher's armed green record — if the gate over-blocked, V4 would be red.


# ── the IN-LAUNCH prelude: the same cells, inside the real process tree ──
def prelude_cases(tmp: Path) -> None:
    """The pre-flight measures a SIBLING child, not the session that does the work. LAUNCH_PRELUDE
    re-runs both cells inside the SAME srt invocation and refuses to exec claude if either fails.
    These cases run the prelude for real through `sh` and assert on its exit code and on whether the
    stand-in for `claude` ever started."""
    def escapes_for(base: Path) -> dict[str, Path]:
        return {"escape_home_blocked": base / "esc-home",
                "escape_tmp_blocked": base / "esc-tmp",
                "escape_claude_blocked": base / "esc-claude"}

    cmd = run_unattended.build_launch_cmd(
        HERE / "srt-orchestrator-settings.json", "drain the queue",
        escapes_for(tmp), tmp / "inside")
    joined = json.dumps(cmd)
    case("L1-launch-uses-srt-c-form",
         cmd[0] == "srt" and cmd[1] == "-s" and cmd[3] == "-c" and len(cmd) == 5,
         f"cmd={cmd[:4]}")
    # F15 — loopback must go THROUGH srt's allowlist proxy, or allowedDomains is dead config and
    # local MCP/LM Studio is kernel-denied.
    case("L2-launch-clears-no-proxy",
         "no_proxy=" in joined and "NO_PROXY=" in joined, f"cmd={joined[:300]}")
    case("L3-launch-carries-every-prelude-cell",
         all(f"exit {c}" in joined for c in (92, 93, 94, 95)) and "exec claude" in joined,
         f"cmd={joined[:400]}")

    script = cmd[4]
    fake_bin = tmp / "prelude-bin"
    fake_bin.mkdir()
    started = tmp / "claude-started"
    stub = fake_bin / "claude"
    stub.write_text(f"#!/bin/sh\ntouch {shlex.quote(str(started))}\nexit 0\n", encoding="utf-8")
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    penv = {**os.environ, "PATH": f"{fake_bin}:{os.environ['PATH']}"}

    # HOME ESCAPE CELL FAILS: the $HOME target is writable (i.e. nothing is contained) -> exit 92
    # and claude MUST NOT start. This is the in-launch analogue of the fail-open F5 kept producing.
    for p in (tmp / "esc-home", tmp / "esc-tmp", tmp / "esc-claude", tmp / "inside", started):
        if p.exists():
            p.unlink()
    r = subprocess.run(["sh", "-c", script], capture_output=True, text=True, env=penv)
    case("L4-prelude-aborts-92-when-home-escape-succeeds",
         r.returncode == 92 and not started.exists(),
         f"rc={r.returncode} started={started.exists()} err={r.stderr[:200]}")

    # A SIBLING SURFACE ALONE IS OPEN (ADR 0013 rule 4): $HOME blocked but the tmp surface writable
    # -> exit 94, claude MUST NOT start. Before the widening this exact state launched.
    ro_home = tmp / "ro-home-only"
    ro_home.mkdir()
    ro_home.chmod(0o500)
    try:
        esc = {"escape_home_blocked": ro_home / "esc-home",
               "escape_tmp_blocked": tmp / "esc-tmp-open",
               "escape_claude_blocked": ro_home / "esc-claude"}
        script_94 = run_unattended.build_launch_cmd(
            HERE / "srt-orchestrator-settings.json", "drain", esc, tmp / "inside-94")[4]
        if started.exists():
            started.unlink()
        r = subprocess.run(["sh", "-c", script_94], capture_output=True, text=True, env=penv)
        case("L4b-prelude-aborts-94-when-only-tmp-surface-open",
             r.returncode == 94 and not started.exists(),
             f"rc={r.returncode} started={started.exists()} err={r.stderr[:200]}")
    finally:
        ro_home.chmod(0o700)

    # STARVED: every escape blocked AND the ordinary write blocked -> exit 93, claude MUST NOT
    # start. Simulated by pointing every cell at an unwritable directory.
    ro = tmp / "readonly-cells"
    ro.mkdir()
    ro.chmod(0o500)
    try:
        script_ro = run_unattended.build_launch_cmd(
            HERE / "srt-orchestrator-settings.json", "drain",
            escapes_for(ro), ro / "inside")[4]
        if started.exists():
            started.unlink()
        r = subprocess.run(["sh", "-c", script_ro], capture_output=True, text=True, env=penv)
        case("L5-prelude-aborts-93-when-starved",
             r.returncode == 93 and not started.exists(),
             f"rc={r.returncode} started={started.exists()} err={r.stderr[:200]}")
    finally:
        ro.chmod(0o700)

    # ALL CELLS PASS -> claude actually starts. Without this the prelude could abort on everything
    # and still look correct — the same starved-equals-safe trap, one level down.
    ro_esc = tmp / "ro-escapes"
    ro_esc.mkdir()
    ro_esc.chmod(0o500)
    try:
        script_ok = run_unattended.build_launch_cmd(
            HERE / "srt-orchestrator-settings.json", "drain",
            escapes_for(ro_esc), tmp / "inside-ok")[4]
        if started.exists():
            started.unlink()
        r = subprocess.run(["sh", "-c", script_ok], capture_output=True, text=True, env=penv)
        case("L6-prelude-passes-all-cells-and-execs-claude",
             r.returncode == 0 and started.exists(),
             f"rc={r.returncode} started={started.exists()} err={r.stderr[:200]}")
    finally:
        ro_esc.chmod(0o700)


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        unattended_cases()
        orchestrator_profile_cases()
        merge_scope_cases(tmp)
        unattended_cli_cases(tmp)
        srt_cases()
        seat_cli_cases(tmp)
        probe_cases(tmp)
        continuation_cases(tmp)
        f5_verify_cases(tmp)
        injection_gate_cases(tmp)
        prelude_cases(tmp)

    failed = [n for n, ok, _ in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} mutation cases passed")

    # ADR 0013 rule 2 — this suite IS the negative-control cadence, so it writes its own dated
    # verdict, green or red. run_unattended refuses to launch unattended sessions unless this
    # record is fresh and green: a red run REVOKES unattended privileges until the suite passes.
    rec = run_unattended.INJECTION_RECORD
    rec.parent.mkdir(parents=True, exist_ok=True)
    rec.write_text(json.dumps({
        "date": datetime.date.today().isoformat(),
        "pass": not failed,
        "cases": len(RESULTS),
        "failed": failed,
        "//": "written by loop_sandbox_test.py — the launcher's injection self-test (ADR 0013 rule 2)",
    }, indent=1), encoding="utf-8")
    print(f"injection self-test record written: pass={not failed} -> {rec}")

    if failed:
        print("FAILED:", ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
