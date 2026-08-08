#!/usr/bin/env python3
"""
Seat sandbox wrapper — runs a local-model seat under `sandbox-runtime` (ADR 0009 Phase 4).

WHAT THIS IS
    The unattended launch path for scripts/bus/local_model_seat.py: wraps the seat subprocess in
    `srt` (@anthropic-ai/sandbox-runtime) so D10's no-tools ceiling gets an OS wall under it —
    localhost-only network (the LM Studio endpoint), writes confined to the bus maildir, credential
    paths unreadable. The WALL is new, not the seat — with ONE honest exception the security gate
    flagged (hardening case): the seat's structured traces (scripts/trace/trace.py) write to
    $LEARNING_DATA_DIR/Traces, OUTSIDE the repo and so outside the './bus' write ceiling. trace.emit
    is fail-open, so a sandboxed seat runs on while its traces silently vanish — the only runs with
    nobody watching become the only runs with no telemetry. Adding the Traces path to allowWrite is
    a path OUTSIDE the repo = an owner values call (filed as a founder action), NOT a seat decision.

FAIL-CLOSED, BY DESIGN
    unattended ⇒ sandboxed (scripts/loop/README.md, the registered rule). No `srt` on PATH →
    REFUSE. ~/.srt-settings.json missing or diverged from the tracked copy → REFUSE (srt reads
    ONLY the home path, so a diverged home config would silently enforce something other than
    what this repo reviews). Never warn-and-run-unsandboxed. Owner-run seats in an interactive
    session may still invoke local_model_seat.py directly — that path is watched, this one is not.

NOTE srt-settings.json here is CANONICAL and comment-free on purpose: srt's tolerance of unknown
    keys is unverified, so the file carries nothing but schema keys. Docs live in README.md.
    srt-settings.json invariants mirror run_unattended.py's — keep the two ceilings in sync.

Usage:
    python3 scripts/loop/run_seat_sandboxed.py [--dry-run] [--] <local_model_seat.py args...>
    python3 scripts/loop/run_seat_sandboxed.py --install-config   # explicit the owner setup step

Exit codes: 0 launched/dry-run/installed · 1 REFUSED · otherwise srt's own exit code.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
CANONICAL_CONFIG = HERE / "srt-settings.json"
SEAT_SCRIPT = REPO / "scripts" / "bus" / "local_model_seat.py"

ALLOWED_DOMAIN_CEILING = {"localhost", "127.0.0.1"}
REQUIRED_READ_DENIES = {"~/.ssh", "~/.aws"}
# The seat may write ONLY the bus maildir. Anything wider (a "/", a "~") is policy self-widening.
ALLOWED_WRITE_CEILING = {"./bus"}


def home_config_path() -> Path:
    """Separate function so the test suite can point HOME at a scratch dir."""
    return Path.home() / ".srt-settings.json"


ALLOWED_NETWORK_KEYS = {"allowedDomains", "deniedDomains", "allowUnixSockets", "allowLocalBinding"}
ALLOWED_FILESYSTEM_KEYS = {"denyRead", "allowWrite", "denyWrite"}  # NO allowRead — it re-grants (hardening case)


def srt_config_rejected(timeout: int = 60) -> str | None:
    """Ask `srt` ITSELF whether it accepts the home config. Returns a reason when it does NOT,
    else None. Requires `srt` on PATH (callers check that first).

    WHY THIS EXISTS (tuning session 2026-08-06, ADR 0009 Phase 5). srt validates its config
    against its own schema, and the two failure paths are NOT symmetric:
      - config passed explicitly with `-s`  -> srt REFUSES to run ("Refusing to run with the
        default config"). Loud, fail-closed.
      - config at the DEFAULT HOME PATH     -> srt prints the schema errors, silently substitutes
        its BUILT-IN DEFAULT policy, and RUNS THE COMMAND ANYWAY (exit 0).
    Production reads the home path — the silent branch. So a config this repo reviewed can be
    entirely discarded at runtime while the seat launches, exits 0, and enforces a policy nobody
    here ever wrote. Observed for real: the tracked config was schema-invalid for the installed
    srt, and every write (including the './bus' grant) was denied by srt's default instead.

    validate_srt_config() cannot close this: it checks OUR invariants, and it was itself demanding
    a shape srt rejects (`allowUnixSockets: false`). Re-implementing srt's schema here is what
    produced the drift in the first place, so we ask the authority instead of guessing.
    """
    probe = subprocess.run(["srt", "-c", "true"], capture_output=True, text=True, timeout=timeout)
    blob = f"{probe.stdout}\n{probe.stderr}"
    if "Invalid configuration" in blob or "Refusing to run" in blob:
        detail = "; ".join(ln.strip(" -") for ln in blob.splitlines() if ln.strip().startswith("-"))
        return detail or "srt reported the config invalid"
    if probe.returncode != 0:
        return f"srt exited {probe.returncode} on a trivial command: {blob.strip()[:300]}"
    return None


def validate_srt_config(cfg: dict) -> list[str]:
    """Invariants for the seat sandbox config. Empty list = safe. Mirrors run_unattended's
    allowlist philosophy — unknown/widening keys are REFUSED, not ignored (security gate F2)."""
    problems: list[str] = []

    if not isinstance(cfg, dict):
        return ["srt config is not a JSON object — nothing to enforce"]

    extra = set(cfg) - {"network", "filesystem"}
    if extra:
        problems.append(f"srt config carries unknown top-level keys: {sorted(extra)}")

    net = cfg.get("network")
    if net is not None and not isinstance(net, dict):
        problems.append("srt config 'network' must be an object")
        net = {}
    net = net or {}
    nunknown = set(net) - ALLOWED_NETWORK_KEYS
    if nunknown:
        problems.append(f"network carries unknown keys: {sorted(nunknown)}")
    domains = set(net.get("allowedDomains") or [])
    if not domains:
        problems.append("network.allowedDomains missing — must be the explicit loopback allowlist")
    beyond = domains - ALLOWED_DOMAIN_CEILING
    if beyond:
        problems.append(f"allowedDomains beyond loopback: {sorted(beyond)} — an external domain "
                        f"is an exfiltration channel and an owner decision")
    # srt's schema types this as an ARRAY of socket paths, not a boolean (verified live against the
    # installed srt, tuning session 2026-08-06: `allowUnixSockets: false` is rejected with
    # "Expected array, received boolean"). The invariant is unchanged in MEANING — grant no sockets —
    # but it must be spelled the way srt accepts, or the whole config is rejected and srt silently
    # substitutes its own default policy. An EMPTY array is the only accepted spelling of "none";
    # any entry is a grant, and a granted unix socket (docker.sock) IS the host.
    if net.get("allowUnixSockets") != []:
        problems.append("network.allowUnixSockets must be an EMPTY array [] — srt rejects the "
                        "boolean form outright, and any entry grants a socket; a granted unix "
                        "socket (docker.sock) IS the host (your dated platform-capability notes escape list)")
    if net.get("allowLocalBinding") is not False:
        problems.append("network.allowLocalBinding must be false — the seat is a CLIENT of "
                        "LM Studio; it never serves")

    fs = cfg.get("filesystem")
    if fs is not None and not isinstance(fs, dict):
        problems.append("srt config 'filesystem' must be an object")
        fs = {}
    fs = fs or {}
    funknown = set(fs) - ALLOWED_FILESYSTEM_KEYS
    if funknown:
        problems.append(f"filesystem carries unknown/widening keys: {sorted(funknown)} — allowRead "
                        f"in particular can beat denyRead and re-grant a credential path (hardening case)")
    missing = REQUIRED_READ_DENIES - set(fs.get("denyRead") or [])
    if missing:
        problems.append(f"filesystem.denyRead missing {sorted(missing)} — the sandbox contains "
                        f"the process, never the credential")
    wide = set(fs.get("allowWrite") or []) - ALLOWED_WRITE_CEILING
    if wide:
        problems.append(f"filesystem.allowWrite beyond the bus maildir: {sorted(wide)} — write "
                        f"scope is the D10 boundary; widening it is policy self-widening")

    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1].strip())
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--install-config", action="store_true",
                    help="explicit setup: copy the tracked srt-settings.json to ~/.srt-settings.json")
    ap.add_argument("--force", action="store_true",
                    help="with --install-config: overwrite a diverged home config (F11)")
    ap.add_argument("seat_args", nargs="*", help="passed through to local_model_seat.py")
    args = ap.parse_args(argv)

    try:
        canonical = json.loads(CANONICAL_CONFIG.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        print(f"REFUSED: cannot read {CANONICAL_CONFIG}: {e}", file=sys.stderr)
        return 1

    problems = validate_srt_config(canonical)
    if problems:
        print("REFUSED: srt-settings.json fails its own invariants:", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 1

    home_cfg = home_config_path()

    if args.install_config:
        # 0600 + refuse to clobber a diverged file without --force (F11): make tampering visible
        # rather than silently overwritten.
        if home_cfg.is_file() and not args.force:
            existing = home_cfg.read_text(encoding="utf-8")
            if json.loads(existing) != canonical:
                print(f"REFUSED: {home_cfg} exists and DIFFERS from the tracked config. Re-run with "
                      f"--force to overwrite (inspect it first — it may have been tampered with).",
                      file=sys.stderr)
                return 1
        home_cfg.write_text(CANONICAL_CONFIG.read_text(encoding="utf-8"), encoding="utf-8")
        home_cfg.chmod(0o600)
        print(f"installed: {home_cfg} (0600, from {CANONICAL_CONFIG.relative_to(REPO)})")
        return 0

    # F12: the "./bus" write ceiling only means repo/bus because we pin cwd=REPO below. If
    # BUS_ROOT is overridden elsewhere, the real mailbox lands outside the write set — refuse.
    bus_root = os.environ.get("BUS_ROOT")
    if bus_root and Path(bus_root).resolve() != (REPO / "bus").resolve():
        print(f"REFUSED: BUS_ROOT={bus_root} points outside repo/bus, but the srt write ceiling is "
              f"'./bus' relative to the repo — the seat's writes would fall outside the sandbox "
              f"write set. Unset BUS_ROOT or point it at repo/bus.", file=sys.stderr)
        return 1

    if shutil.which("srt") is None:
        print("REFUSED: `srt` not on PATH — unattended ⇒ sandboxed, and there is no sandbox to "
              "run under. Install is ask-gated: `npm i -g @anthropic-ai/sandbox-runtime` "
              "(filed as a founder action). Fail-closed by design.", file=sys.stderr)
        return 1

    if not home_cfg.is_file():
        print(f"REFUSED: {home_cfg} does not exist — srt reads ONLY the home path. "
              f"Run --install-config (explicit the owner step).", file=sys.stderr)
        return 1
    try:
        home = json.loads(home_cfg.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        print(f"REFUSED: cannot parse {home_cfg}: {e}", file=sys.stderr)
        return 1
    if home != canonical:
        print(f"REFUSED: {home_cfg} diverged from the tracked {CANONICAL_CONFIG.name} — a "
              f"diverged home config silently enforces something this repo never reviewed. "
              f"Re-run --install-config.", file=sys.stderr)
        return 1

    # F13 (tuning session 2026-08-06): srt must ACCEPT the config, not merely match our copy of it.
    # A schema-invalid config at the home path is silently replaced by srt's own default and the
    # command runs anyway — see srt_config_rejected(). Checked AFTER the divergence check so the
    # message order goes local-shape -> divergence -> srt's own verdict.
    try:
        rejected = srt_config_rejected()
    except Exception as e:  # noqa: BLE001 — cannot confirm acceptance => cannot claim a sandbox
        print(f"REFUSED: could not ask srt whether it accepts {home_cfg} ({e}). Fail-closed: an "
              f"unconfirmed sandbox is not a sandbox.", file=sys.stderr)
        return 1
    if rejected:
        print(f"REFUSED: srt does NOT accept {home_cfg} — it would discard this policy, fall back "
              f"to its own default, and run anyway. Schema errors: {rejected}", file=sys.stderr)
        return 1

    seat_cmd = " ".join(shlex.quote(a) for a in
                        ["python3", str(SEAT_SCRIPT), *args.seat_args])

    # F14 (tuning session 2026-08-06): `srt <string>` does NOT shell-interpret — it execs the whole
    # string as one program name ("python3 '…/local_model_seat.py' --seat x: command not found"), so
    # the previous shape could never have launched a seat. `-c` is the documented sh -c form. The
    # separate-argv form (`srt python3 --version`) is worse than wrong: srt's own parser swallows
    # leading options, printing srt's version instead of Python's.
    #
    # F15 (same session): srt exports `no_proxy=localhost,127.0.0.1,…`, which routes loopback AROUND
    # its allowlist proxy — and the Seatbelt profile then denies the direct connection, so the seat
    # could not reach LM Studio at all (allowedDomains was dead config). Clearing no_proxy inside the
    # sandbox sends loopback THROUGH the proxy, where `allowedDomains` actually applies. This does
    # NOT widen the sandbox: raw sockets to loopback stay kernel-blocked and non-allowlisted hosts
    # still get 403 — both verified live. It is strictly tighter than `allowLocalBinding: true`,
    # which also works but opens all of loopback. srt rejects host:port patterns, so the grant is
    # "localhost over the proxy", not "LM Studio's port only".
    cmd = ["srt", "-c", f"no_proxy= NO_PROXY= {seat_cmd}"]

    # F9 (the owner 2026-07-27, "route under bus/"): the seat's trace stream defaults to the learning
    # vault, which is OUTSIDE this sandbox's './bus' write ceiling — so a sandboxed seat's traces
    # would silently vanish (trace.emit fails open). Point AOL_TRACE_DIR inside the ceiling so the
    # only runs with nobody watching keep their telemetry. bus/traces is under './bus', so no
    # widening of the sandbox is needed. cwd=REPO makes the relative bus root resolve correctly.
    trace_dir = REPO / "bus" / "traces"
    env = {**os.environ, "AOL_TRACE_DIR": str(trace_dir)}

    if args.dry_run:
        print("DRY-RUN — would launch (cwd=REPO):")
        print(json.dumps(cmd, indent=1))
        print(f"env: AOL_TRACE_DIR={trace_dir}")
        return 0

    return subprocess.run(cmd, cwd=REPO, env=env).returncode


if __name__ == "__main__":
    sys.exit(main())
