#!/usr/bin/env python3
"""run_suites.py — run the project's validation suites CONCURRENTLY, without letting them race.

WHY THIS EXISTS
  The validation set is run many times in a working session, and it was serial: measured
  2026-08-01 on this repo, 20 suites = 61.0s wall, of which three suites (commit_gate_test 21.4s,
  evaluator_tripwire_test 20.6s, push_gate_test 9.5s) are 84%. Those three are the ones that build
  real git repos and shell out per case, so they spend nearly all of that wall time waiting on
  child processes on ONE core — the machine is idle while the seat waits. Running them side by
  side costs nothing but scheduling.

THE HAZARD THIS FILE IS MOSTLY ABOUT
  "Run them all at once" is wrong here, and quietly so. Two suites mutate the REAL repo tree in
  place and restore it afterwards:
    * scripts/harness-gates/rule_owners_test.py — corrupts docs/harness/rule-owners.json,
      AGENTS.md (standard workflow), AGENTS.md (non-negotiables), AGENTS.md and
      CLAUDE.md one at a time, asserts check-harness.py CATCHES each, and restores byte-for-byte.
    * scripts/prompt-guard/mutation_test.py — writes scripts/prompt-guard/_mutant.py and unlinks it.
  Nearly every other suite loads check-harness.py against that same real corpus. Overlap them and
  a reader sees a deliberately-broken corpus: at best a flaky FAIL, at worst a suite that passes
  for the wrong reason. A parallel runner that produced a false green would be a worse defect than
  the slowness it fixed, so isolation is declared per suite and the DEFAULT IS EXCLUSIVE — an
  unclassified suite runs alone. Being slow is recoverable; being wrong is not.

WHAT IT WILL NOT DO
  It never reports a green it did not earn. Every entry in the config becomes a suite that must
  reach a verdict: a malformed entry is a FAILURE, never a quiet omission, and the header prints
  the configured count next to the run count so "some of them ran" cannot render as "they all
  passed". An unreadable or empty config is a FAIL rather than an empty pass, and a filtered run
  is labelled PARTIAL, exits 2, and says in its own last line that it is not full-set evidence.

WORKTREE INTEGRITY — the one control here that is not about scheduling
  Every git-tracked file is content-hashed before the first suite and again after the last, both
  inside the whole-run lock. Any change outside WRITE_ALLOWLIST is a HARD FAIL naming the files.
  Three of four round-5 council lenses converged on this independently, and the maintainer ruled it in
  on 2026-08-04. The reasoning is in _tracked_digest and is worth reading before touching it: the
  point is not that suites are suspected of writing the repo, it is that a per-test baseline CANNOT
  detect it — round 5 found a regression case that took its baseline after the damage and printed
  PASS while 6 of 7 rows of the knowledge store were deleted. Only a baseline outside every test
  can be positioned correctly.

  Three of those guarantees exist because an independent security review (2026-08-01) broke the
  first version of this file and the coordinator reproduced each break on its own fixtures:
    * an entry whose `cmd` key was misspelled was silently dropped — 3 suites configured, 1 ran,
      "✓ 1/1 passed", exit 0. That was WEAKER than the serial verify.py it parallels, which
      subscripts s["cmd"] and dies loudly on the same config.
    * the known-exclusive override was keyed on the DISPLAY NAME, so renaming a suite (a
      readability edit) dropped it into the parallel pool: measured 0 exclusive, full overlap.
      It is now keyed on the resolved command target, which is the thing that does the damage.
    * nothing stopped two runners overlapping. That is worse than a flaky red: rule_owners_test
      snapshots a file, corrupts it and restores it, so a second run can snapshot the CORRUPTED
      text and "restore" it permanently into AGENTS.md or CLAUDE.md. A whole-run flock now makes
      a second run refuse.

RUN:
  python3 scripts/qas/run_suites.py              # full set, parallel where safe
  python3 scripts/qas/run_suites.py --serial     # one at a time (the old behaviour, for a bisect)
  python3 scripts/qas/run_suites.py --only evaluator_tripwire_test commit_gate_test
  python3 scripts/qas/run_suites.py --jobs 4
EXIT CODES (a caller must be able to tell "green" from "green but incomplete"):
  0 = full set, everything passed.   1 = a suite failed, the config/run is broken, or the run
      changed a git-tracked file outside the allowlist.
  2 = everything that ran passed, but the run was PARTIAL — never full-set evidence.
GOTCHA: the per-suite timeouts in the config were calibrated against SERIAL wall time. Under
parallelism a heavily-loaded suite runs slower, so a marginal timeout shows up as rc=124. That
direction is safe (a false red, never a false green) — widen the timeout in the config rather
than reaching for --serial, and never paper over it.

KEEP IN SYNC WITH: .claude/qas-verify.json (`validation`) is the single source of truth for the
suite list — this file deliberately holds no second copy of it. scripts/qas/verify.py runs the
same list serially for its D2 check; this runner is not wired into it (that is gate code and a
separate, security-gated change).
"""
from __future__ import annotations

import argparse
import errno
import fcntl
import hashlib
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

CONFIG_REL = ".claude/qas-verify.json"
LOCK_REL = ".claude/.run_suites.lock"

#: Scripts known to mutate shared REAL-repo state, so they may never overlap anything else.
#: Matched on the resolved command TARGET (basename), never on the config's display name: the name
#: is free text with no binding to what runs, so keying on it meant a rename silently disarmed the
#: protection (security review 2026-08-01, reproduced — renaming rule_owners_test to rule_owners
#: put it in the parallel pool with full overlap). Both entries corrupt-and-restore files that
#: other suites read. Keep in step with the file header.
_KNOWN_EXCLUSIVE_SCRIPTS = {"rule_owners_test.py", "prompt_guard_mutation_test.py",
                            "mutation_test.py"}

HERMETIC, EXCLUSIVE = "hermetic", "exclusive"

RC_MALFORMED = 126     #: config entry could not be turned into a runnable command

#: Tracked paths a suite run is ALLOWED to change. Deliberately tiny and deliberately explicit —
#: an allowlist that grows is the mechanism by which this whole control stops working.
#:   docs/status/prompt-guard.log — the prompt-guard suites append one line per invocation, which
#:   is the guard's own audit trail; suppressing it would be worse than allowing it.
#: Anything else is a HARD FAIL. If a new suite legitimately writes a tracked file, the right
#: answer is almost always to make the suite write to a temp dir instead: a suite that mutates the
#: repo is a suite that can make the next suite pass for the wrong reason.
WRITE_ALLOWLIST = {"docs/status/prompt-guard.log"}


class Suite:
    """One configured validation entry plus how it may be scheduled.

    A malformed entry becomes a Suite carrying `error` rather than being dropped. That is the
    single most important property here: the first version filtered unusable entries out of the
    list, so a misspelled `cmd` key removed a suite from the evidence set while the run still
    exited 0 saying everything passed. Every configured entry must reach a verdict.

    `isolation` is read from the entry's `isolation` key; anything other than an explicit
    "hermetic" is treated as EXCLUSIVE. That asymmetry is the safety property: a suite nobody has
    classified must not be assumed race-free just because the key is absent. A `hermetic` claim is
    additionally overridden when the command targets a script known to mutate the real tree.
    """

    def __init__(self, raw: object, index: int) -> None:
        self.error: str | None = None
        self.name = f"<entry {index}>"
        self.cmd: list[str] = []
        self.timeout = 120
        declared = None

        if not isinstance(raw, dict):
            self.error = f"config entry is {type(raw).__name__}, expected an object"
        else:
            self.name = str(raw.get("name") or f"<unnamed entry {index}>")
            cmd = raw.get("cmd")
            if not isinstance(cmd, list) or not cmd or not all(isinstance(c, str) for c in cmd):
                self.error = "no usable `cmd` (must be a non-empty list of strings)"
            else:
                self.cmd = cmd
            try:
                self.timeout = int(raw.get("timeout", 120))
                if self.timeout <= 0:
                    raise ValueError("must be positive")
            except (TypeError, ValueError) as e:
                self.error = self.error or f"bad `timeout`: {e}"
            declared = raw.get("isolation")

        target = Path(self.cmd[-1]).name if self.cmd else ""
        self.forced_exclusive = target in _KNOWN_EXCLUSIVE_SCRIPTS
        if declared == HERMETIC and not self.forced_exclusive:
            self.isolation = HERMETIC
        else:
            self.isolation = EXCLUSIVE
        self.undeclared = declared not in (HERMETIC, EXCLUSIVE)

        # Filled by the run
        self.rc: int | None = RC_MALFORMED if self.error else None
        self.secs = 0.0
        self.tail: str = self.error or ""

    @property
    def ok(self) -> bool:
        return self.rc == 0


def _run_one(s: Suite, root: Path) -> Suite:
    """Execute one suite and record its verdict on the Suite. Never raises.

    AOL_TRACE=0 mirrors verify.py: these suites exercise fixtures, and fixture verdicts must never
    reach the real trace corpus (ADR 0012 kill-switch). A crash, a missing interpreter and a
    timeout are all recorded as failures with a distinguishable rc rather than swallowed — a
    runner that treats "could not run" as "nothing to report" is the silent-skip class.
    """
    t0 = time.time()
    try:
        p = subprocess.run(s.cmd, cwd=str(root), capture_output=True, text=True,
                           timeout=s.timeout, env={**os.environ, "AOL_TRACE": "0"})
        s.rc = p.returncode
        out = (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        s.rc, out = 124, f"TIMEOUT after {s.timeout}s"
    except Exception as e:                                   # missing binary, bad cmd, …
        s.rc, out = 127, f"could not run: {e}"
    s.secs = time.time() - t0
    lines = [ln for ln in out.strip().splitlines() if ln.strip()]
    if not lines:
        s.tail = "<no output>"
    elif s.rc == 0:
        s.tail = lines[-1].strip()[:110]
    else:
        # A failing suite's last line is usually a summary counter ("3/57 passed"); the case that
        # actually broke is further up. Keep enough to act on without re-running it.
        s.tail = "\n        ".join(ln.strip()[:150] for ln in lines[-15:])
    return s


def _load(root: Path) -> tuple[list[Suite], str | None]:
    """(suites, fatal_error). EVERY configured entry yields a Suite — none is ever filtered out.

    Dropping unusable entries is what let a misspelled `cmd` key shrink the evidence set silently,
    so malformation is carried on the Suite as a failure instead. A fatal error (no config, bad
    JSON, `validation` not a list) comes back as a message so main() keeps the single "nothing to
    run is a FAIL" decision in one place.
    """
    try:
        cfg = json.loads((root / CONFIG_REL).read_text(encoding="utf-8"))
    except Exception as e:
        return [], f"{CONFIG_REL} missing/unreadable ({e}); the runner is not wired"
    if not isinstance(cfg, dict):
        return [], f"{CONFIG_REL} is not an object"
    raw = cfg.get("validation", [])
    if not isinstance(raw, list):
        return [], f"{CONFIG_REL}: `validation` is {type(raw).__name__}, expected a list"
    return [Suite(r, i) for i, r in enumerate(raw)], None


def _config_digest(root: Path) -> str:
    """Short SHA-256 of the config, printed in the header so a green transcript is attributable to
    a specific suite list — otherwise a run against a fixture tree looks identical to a real one."""
    try:
        return hashlib.sha256((root / CONFIG_REL).read_bytes()).hexdigest()[:12]
    except Exception:
        return "unknown"


def _tracked_digest(root: Path) -> dict[str, str] | None:
    """{repo-relative path: sha256 of its CONTENT} for every git-tracked file. None if git fails.

    WHY THIS EXISTS — THE STRONGEST SINGLE RECOMMENDATION OF THE ROUND-5 COUNCIL (three of four
    lenses converged on it independently, ruled by the maintainer, 2026-08-04). Round 5 found a regression case
    that could not fail: it took its "before" measurement AFTER the destructive operations had
    already run, and the line it claimed to guard never executed. The load-bearing diagnosis is not
    that the case was written badly — it is that NO per-test baseline can be positioned correctly,
    because the test is inside the window it is trying to measure. Moving the baseline into the
    RUNNER puts it somewhere no individual suite can reach. The same control catches four separate
    round-5 findings (C1, C2, M4, M6) without knowing that any of them exist, which is the property
    worth having: it is not a check for a defect, it is a check for a CLASS.

    WHY CONTENT HASHES AND NOT `git status --porcelain` DIFFING, which was the cheaper candidate:
    porcelain reports a file's STATE, not its bytes. A file already dirty before the run shows as
    " M path" both before and after, so a suite that further corrupted an already-modified file
    would be invisible — and "already modified" is the normal condition of a working tree
    mid-change, i.e. exactly when this control matters. Content hashing has no such blind spot.
    Cost, measured on this repo 2026-08-04: 335 tracked files / 3.0 MB / ~25 ms per snapshot,
    against a ~33 s run. There is no trade to make.

    UNTRACKED FILES ARE OUT OF SCOPE, on purpose: suites legitimately create temp artefacts, and a
    control that fires on those gets switched off within a week. What must not change is content
    that is under version control — the corpus every other suite reads.

    Returns None rather than {} when git cannot be asked, so "I could not measure" is never spelled
    the same way as "nothing changed" (the UNREADABLE_BLOB posture, one file over).
    """
    try:
        r = subprocess.run(["git", "-C", str(root), "ls-files", "-z"],
                           capture_output=True, timeout=60)
        if r.returncode != 0:
            return None
        rels = [p for p in r.stdout.decode("utf-8", "surrogateescape").split("\0") if p]
    except Exception:
        return None
    out: dict[str, str] = {}
    for rel in rels:
        f = root / rel
        try:
            if f.is_symlink():
                # Hash the LINK TARGET, not the file it points at: repointing a symlink is a
                # content change even when the destination bytes are untouched.
                out[rel] = "symlink:" + hashlib.sha256(
                    os.readlink(f).encode("utf-8", "surrogateescape")).hexdigest()
            elif f.is_file():
                out[rel] = hashlib.sha256(f.read_bytes()).hexdigest()
            else:
                out[rel] = "MISSING"     # tracked but not on disk — a deletion is a change
        except Exception:
            out[rel] = "UNREADABLE"
    return out


def _integrity_delta(before: dict[str, str] | None,
                     after: dict[str, str] | None) -> tuple[list[str], str | None]:
    """(changed tracked paths outside the allowlist, why-it-could-not-be-measured)."""
    if before is None or after is None:
        return [], ("git could not be asked for the tracked file list, so worktree integrity was "
                    "NOT measured this run")
    changed = sorted(
        set(before) ^ set(after)
        | {p for p in set(before) & set(after) if before[p] != after[p]})
    return [p for p in changed if p not in WRITE_ALLOWLIST], None


def main() -> int:
    ap = argparse.ArgumentParser(description="Run the validation suites, in parallel where safe.")
    ap.add_argument("--serial", action="store_true", help="run one at a time (bisecting a race)")
    ap.add_argument("--jobs", type=int, default=0,
                    help="max concurrent suites (default: min(16, cores))")
    ap.add_argument("--only", nargs="+", metavar="NAME", help="run only these (PARTIAL run)")
    ap.add_argument("--root", metavar="DIR", default=None,
                    help="project root to run in (default: this file's repo). Exists so "
                         "run_suites_test.py can point the runner at a fixture tree — a runner "
                         "that can only ever run the real set cannot be shown able to fail.")
    args = ap.parse_args()

    if args.jobs < 0:
        ap.error("--jobs must be >= 1 (0 means 'default'); a negative pool would only crash "
                 "AFTER the exclusive phase had already mutated and restored real repo files")
    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parents[2]
    suites, fatal = _load(root)
    if fatal:
        print(f"FAIL — {fatal}", file=sys.stderr)
        return 1
    if not suites:
        print("FAIL — no validation suites configured; a run of nothing is not a pass",
              file=sys.stderr)
        return 1
    configured = len(suites)

    skipped: list[Suite] = []
    if args.only:
        wanted = set(args.only)
        unknown = wanted - {s.name for s in suites}
        if unknown:
            print(f"FAIL — --only names no such suite: {', '.join(sorted(unknown))}",
                  file=sys.stderr)
            return 1
        skipped = [s for s in suites if s.name not in wanted]
        suites = [s for s in suites if s.name in wanted]

    excl = [s for s in suites if s.isolation == EXCLUSIVE]
    herm = [s for s in suites if s.isolation == HERMETIC]
    # The suites are subprocess- and disk-bound (git), not CPU-bound, so oversubscribing cores is
    # correct here. MEASURED on a 24-core machine, full 21-suite set, 2 runs each:
    #   jobs=4 -> 26.3s · 6 -> 25.2s · 8 -> 20.3s · 12 -> 18.7s · 16 -> 18.3s · 21 -> 18.7s
    # It plateaus at ~16 because the big suites are themselves internally parallel now; past that
    # the limit is disk, not scheduling. Capped at 16 so a many-core machine does not launch a
    # process storm for no gain.
    jobs = args.jobs or max(2, min(16, os.cpu_count() or 4))

    print(f"root {root} · config {_config_digest(root)} · {configured} configured")
    print(f"{len(suites)} selected: {len(herm)} parallel (jobs={jobs}), "
          f"{len(excl)} exclusive{' — SERIAL MODE' if args.serial else ''}")
    undeclared = [s.name for s in suites if s.undeclared and not s.error]
    if undeclared:
        print(f"  note: {len(undeclared)} suite(s) declare no `isolation` and were run ALONE "
              f"(fail-safe): {', '.join(undeclared)}")
    forced = [s.name for s in suites if s.forced_exclusive]
    if forced:
        print(f"  note: {len(forced)} suite(s) target a known real-tree-mutating script and were "
              f"forced EXCLUSIVE regardless of config: {', '.join(forced)}")

    runnable = [s for s in suites if not s.error]
    excl = [s for s in runnable if s.isolation == EXCLUSIVE]
    herm = [s for s in runnable if s.isolation == HERMETIC]

    t0 = time.time()
    # ONE runner at a time, for the whole run. In-process scheduling cannot help against a second
    # runner (or a verify.py D2 run) started beside this one, and the damage there is not a flaky
    # red: rule_owners_test reads a file, corrupts it, and restores what it read, so an overlapping
    # run can snapshot the CORRUPTED text and write it back permanently. flock is released by the
    # OS when the process dies, so a crashed run leaves no stale lock to clear by hand.
    lock_path = root / LOCK_REL
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        lock_fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o644)
    except OSError as e:
        print(f"FAIL — cannot open the run lock {LOCK_REL} ({e})", file=sys.stderr)
        return 1
    try:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            if e.errno not in (errno.EAGAIN, errno.EACCES):
                raise
            try:
                holder = os.pread(lock_fd, 64, 0).decode().strip() or "unknown"
            except Exception:
                holder = "unknown"
            print(f"FAIL — another suite run holds {LOCK_REL} (pid {holder}). Refusing to start: "
                  f"overlapping runs can permanently corrupt files that a suite is mid-restore on.",
                  file=sys.stderr)
            return 1
        os.ftruncate(lock_fd, 0)
        os.pwrite(lock_fd, str(os.getpid()).encode(), 0)

        # WORKTREE INTEGRITY — baseline taken INSIDE the lock (so no other runner is mid-restore)
        # and BEFORE the first suite. See _tracked_digest for why this lives here and not in a test.
        integrity_before = _tracked_digest(root)

        # Exclusive first and strictly one at a time: while one of these runs it owns the real repo
        # tree, so nothing — parallel or not — may be in flight beside it.
        for s in excl:
            _run_one(s, root)
        if herm:
            if args.serial:
                for s in herm:
                    _run_one(s, root)
            else:
                # Longest-known-first is not available (durations are not recorded), so submit in
                # config order and let the pool drain; with jobs >= the slow-suite count the wall
                # time is the slowest single suite either way.
                with ThreadPoolExecutor(max_workers=jobs) as pool:
                    list(pool.map(lambda s: _run_one(s, root), herm))

        # ...and re-taken after the LAST suite, still inside the lock.
        integrity_after = _tracked_digest(root)
    finally:
        os.close(lock_fd)
    wall = time.time() - t0
    touched, unmeasured = _integrity_delta(integrity_before, integrity_after)

    # Malformed entries never ran, but they are part of the verdict — that is the whole point of
    # not filtering them out.
    ran = excl + herm + [s for s in suites if s.error]
    serial_sum = sum(s.secs for s in ran)
    print("-" * 62)
    for s in sorted(ran, key=lambda x: -x.secs):
        mark = "PASS" if s.ok else "FAIL"
        tag = "" if s.isolation == HERMETIC else " [excl]"
        print(f"  {mark}  {s.secs:6.2f}s  {s.name}{tag}")
        if not s.ok:
            print(f"        rc={s.rc}  {s.tail}")
            if s.cmd:
                print(f"        cmd: {' '.join(s.cmd)}")
    for s in skipped:
        print(f"  SKIP     ——    {s.name}  (not selected by --only)")

    failed = [s for s in ran if not s.ok]
    print("-" * 62)
    speedup = f" ({serial_sum / wall:.1f}x)" if wall > 0 and not args.serial else ""
    print(f"  wall {wall:.2f}s · summed suite time {serial_sum:.2f}s{speedup}")

    # WORKTREE INTEGRITY, reported before the pass/fail line and able to override it. A green suite
    # set that silently rewrote the repo is the worst outcome this runner can produce: every
    # subsequent run reads the damaged corpus, and it renders as an ordinary edit.
    if unmeasured:
        print(f"  ⚠️  {unmeasured}")
    elif touched:
        print(f"  ⛔ WORKTREE INTEGRITY FAILED — the suite run changed {len(touched)} git-tracked "
              f"file(s) that are not on the write allowlist:")
        for p in touched[:20]:
            print(f"       · {p}")
        if len(touched) > 20:
            print(f"       · … and {len(touched) - 20} more")
        print("     A suite that mutates the repo can make the NEXT suite pass for the wrong "
              "reason.\n     Inspect with `git status` / `git diff`, fix the suite to use a temp "
              "dir, and only\n     widen WRITE_ALLOWLIST in run_suites.py if the write is genuinely "
              "the point.")

    # Both are reported before either exits, so an integrity failure never hides which suites went
    # red (and vice versa) — the reader needs both to diagnose either.
    if failed:
        print(f"  ✗ {len(failed)}/{len(ran)} FAILED: {', '.join(s.name for s in failed)}")
    if failed or touched:
        return 1
    # The PARTIAL banner is printed LAST and gets its own exit code. A reader (or a log tail, or a
    # future gate) must not be able to stop at a "✓ ... passed" line and conclude the set is green:
    # exit 2 says "everything that ran passed, and that was not everything".
    print(f"  ✓ {len(ran)}/{configured} configured suite(s) passed")
    if skipped:
        print(f"  ⚠️  PARTIAL RUN — {len(skipped)} suite(s) skipped, NOT full-set evidence "
              f"(exit 2): {', '.join(s.name for s in skipped)}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
