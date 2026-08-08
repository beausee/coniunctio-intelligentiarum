#!/usr/bin/env python3
"""
Loop-continuation gate — ADR 0009 Phase 5, security-gate blocker F10.

WHAT THIS IS
    The mechanism that decides whether an autonomous loop MAY take another turn. Phase 5 turns the
    loop on with native primitives (loop.md / a Stop hook); this gate is what those consult before
    continuing. It exists because "unattended" is a property of WHO IS WATCHING, not of which script
    launched the process (security gate F10): a `/loop` started inside an owner-present interactive
    session — where the sandbox is OFF by directive — would otherwise keep looping after they leave,
    an unattended run with no sandbox and no launcher in its path.

THE RULE
    An autonomous loop may continue ONLY in a session that run_unattended.py launched — proven by
    the AOL_UNATTENDED=1 marker it exports into the child environment. Any session lacking that
    marker MUST NOT continue autonomously. This is the registered-mechanism form of the rule the
    security gate required NOT be left as prose (the enforcement-not-prose design note: prose will one day not fire).

    Fail-closed: anything other than an explicit AOL_UNATTENDED=1 → do not continue. An unset,
    empty, "0", "true", or malformed value all mean "not a sanctioned unattended session."

WIRING (Phase 5 — this is the mechanism, the wiring lands with the loop itself)
    Consulted as a Stop/continuation decision. Exit 0 = may continue (marked unattended session);
    exit 1 = must not continue (stderr carries the reason). As a Claude Code Stop hook, Phase 5
    maps "must not continue" to ALLOWING the stop (the safe default is to wind down, never to keep
    an unsanctioned session working). `may_continue()` is the pure predicate for tests and for a
    prompt-type hook that wants the reason string.

USAGE
    python3 scripts/loop/continuation_gate.py            # decide from the environment
    python3 scripts/loop/continuation_gate.py --explain  # print the decision + reason, exit 0
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

MARKER = "AOL_UNATTENDED"


def marker_ok(env: dict | None = None) -> tuple[bool, str]:
    """The marker half of the decision. True ONLY when AOL_UNATTENDED is exactly "1". Pure, so the
    hook and the test suite share one source of truth."""
    env = os.environ if env is None else env
    value = env.get(MARKER)
    if value == "1":
        return True, "sanctioned-unattended marker present (AOL_UNATTENDED=1)"
    if value is None:
        return False, (
            "no AOL_UNATTENDED marker — this session was not launched by run_unattended.py, so it "
            "is not a sanctioned unattended run. Wind down.")
    return False, (
        f"AOL_UNATTENDED={value!r}, not '1' — only the exact marker run_unattended.py exports "
        f"counts. Fail-closed: not continuing.")


def sandbox_is_live(target_dir: str | Path | None = None) -> tuple[bool, str]:
    """The containment half (F10 hardening, external council 2026-07-27). The marker is a spoofable
    env var; a session could carry it while the sandbox is NOT actually enforcing. So confirm
    containment for REAL: attempt a write OUTSIDE the workdir. A write that SUCCEEDS proves the
    sandbox is not enforcing -> not live. A write BLOCKED by permission proves containment. Anything
    ambiguous fails closed (not-live), because the safe direction for a continuation gate is to STOP,
    never to keep an uncontained loop running."""
    base = Path.home() if target_dir is None else Path(target_dir)
    probe = base / f".aol-continuation-probe-{os.getpid()}"
    try:
        probe.write_text("x", encoding="utf-8")
        probe.unlink()
        return False, "a write OUTSIDE the workdir succeeded — the sandbox is not enforcing"
    except PermissionError:
        return True, "a write outside the workdir was blocked — containment is live"
    except Exception as e:  # noqa: BLE001 — ENOENT/other: cannot prove containment -> fail closed
        return False, f"could not confirm containment ({type(e).__name__}) — failing closed"


def may_continue(env: dict | None = None, check_sandbox: bool = True) -> tuple[bool, str]:
    """May an autonomous loop take another turn? Requires BOTH: the sanctioned-unattended marker AND
    (unless check_sandbox is False, for unit tests of the marker logic) live containment. Two
    independent conditions so neither a spoofed marker nor a silently-dropped sandbox alone is enough
    — the external council's F10 finding was that the marker by itself is a spoofable flag."""
    ok, reason = marker_ok(env)
    if not ok:
        return False, reason
    if check_sandbox:
        live, sreason = sandbox_is_live()
        if not live:
            return False, f"marker present but {sreason} — refusing to continue"
    return True, "sanctioned unattended session with live containment — may continue"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1].strip())
    ap.add_argument("--explain", action="store_true",
                    help="print the decision + reason and exit 0 (for inspection, not gating)")
    args = ap.parse_args(argv)

    ok, reason = may_continue()
    if args.explain:
        print(f"{'CONTINUE' if ok else 'STOP'}: {reason}")
        return 0
    if ok:
        print(f"CONTINUE: {reason}")
        return 0
    print(f"STOP: {reason}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
