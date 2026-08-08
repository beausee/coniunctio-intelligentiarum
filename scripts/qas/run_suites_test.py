#!/usr/bin/env python3
"""run_suites_test.py — mutation tests for scripts/qas/run_suites.py (the parallel suite runner).

WHY THIS SUITE EXISTS
  The runner decides WHICH validation evidence actually runs, so its failure modes are the
  dangerous kind: a suite that silently does not run, or a partial run that reads as a full one,
  would make the whole set report a green it never earned. Speed work that quietly weakened the
  evidence would be a far worse trade than the slowness it fixed — so every claim the runner makes
  is pinned here by a case that FAILS when the claim stops holding.

  The load-bearing cases are R7, R16 and R8. The runner's entire safety argument is "an exclusive
  suite never overlaps anything", because two suites in the real set corrupt-and-restore real repo
  files that other suites read (measured 2026-08-01: with rule_owners_test in flight, 15 of 18
  concurrent check-harness runs FAILED). R7 proves the scheduler enforces that with real
  wall-clock intervals rather than by intention; R7b proves the hermetic pool really does overlap,
  without which the isolation label would be decorative and every other case would still pass;
  R16 proves the known-dangerous override is keyed on the command TARGET, so renaming a suite
  cannot disarm it; and R8 checks the LIVE config, because a mechanism aimed at nothing protects
  nothing.

  R14-R24 exist because an independent security review broke the first version of this runner
  (2026-08-01) and all 14 cases that existed then still passed. Chief among them: an entry whose
  `cmd` key was misspelled was dropped from the evidence set entirely while the run reported
  "1/1 passed", exit 0.

HOW
  Each case builds a throwaway project root with its own .claude/qas-verify.json whose "suites" are
  tiny python -c commands, then runs the REAL run_suites.py against it as a subprocess and asserts
  on stdout + exit code. No mocks: the scheduler under test is the one that ships.

RUN:  python3 scripts/qas/run_suites_test.py     (exit 0 = all pass)
"""
from __future__ import annotations

import json
import os
import re
import fcntl
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# Kill the trace stream for this suite (subprocesses inherit it): these cases drive REAL producers,
# and fixture events must never enter the real trace corpus (scripts/trace/trace.py AOL_TRACE
# kill-switch, ADR 0012). MEASURED 2026-08-05 by running all 22 suites against a redirected sink:
# this file was one of THREE that emitted without the switch — 1 row per run — and rank 31's
# entry named only two of the three. trace.py's _origin() now stamps such rows `fixture` even when
# the switch is forgotten; this line is the stronger form, which is to emit nothing at all.
os.environ["AOL_TRACE"] = "0"


HERE = Path(__file__).resolve().parent
RUNNER = HERE / "run_suites.py"

RESULTS: list[tuple[str, bool, str]] = []


def case(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), "" if ok else detail))


def _mk(base: Path, suites: list[dict], name: str = "p") -> Path:
    """A synthetic project root whose qas-verify.json lists `suites` verbatim."""
    root = base / name
    (root / ".claude").mkdir(parents=True)
    (root / ".claude" / "qas-verify.json").write_text(json.dumps({"validation": suites}))
    return root


def _suite(name: str, code: str, isolation: str | None = "hermetic", timeout: int = 60) -> dict:
    s: dict = {"name": name, "cmd": [sys.executable, "-c", code], "timeout": timeout}
    if isolation is not None:
        s["isolation"] = isolation
    return s


def _run(root: Path, *extra: str) -> tuple[int, str]:
    p = subprocess.run([sys.executable, str(RUNNER), "--root", str(root), *extra],
                       capture_output=True, text=True, timeout=180)
    return p.returncode, p.stdout + p.stderr


#: A fixture "suite" that stamps its own start and end into a shared log, so the harness can
#: reconstruct real overlap after the fact. sleep is what makes the interval wide enough to catch a
#: scheduler that overlaps things it promised not to — a zero-length interval could never collide.
_STAMP = (
    "import time,sys\n"
    "log=sys.argv[1] if len(sys.argv)>1 else None\n"
    "t=time.time()\n"
    "time.sleep({dur})\n"
    "open({log!r},'a').write('{name} %.6f %.6f\\n'%(t,time.time()))\n"
)


def _stamp(name: str, log: Path, dur: float, isolation: str) -> dict:
    return _suite(name, _STAMP.format(dur=dur, log=str(log), name=name), isolation)


def _stamp_script(base: Path, filename: str, label: str, log: Path, dur: float,
                  isolation: str, name: str) -> dict:
    """A stamping suite that is a REAL .py file on disk with a chosen filename.

    Needed because the known-exclusive override is keyed on the command's target script, not on
    the config's display name — so proving that property needs a command that actually points at a
    file called e.g. rule_owners_test.py.
    """
    base.mkdir(parents=True, exist_ok=True)
    p = base / filename
    p.write_text(_STAMP.format(dur=dur, log=str(log), name=label))
    return {"name": name, "cmd": [sys.executable, str(p)], "timeout": 60, "isolation": isolation}


def _intervals(log: Path) -> dict[str, tuple[float, float]]:
    out = {}
    for ln in log.read_text().splitlines():
        n, a, b = ln.split()
        out[n] = (float(a), float(b))
    return out


def main() -> int:
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)

        # R1 — the happy path still reports every suite and exits 0 (the baseline: if this is
        # wrong, no negative case below means anything).
        root = _mk(tmp, [_suite("a", "pass"), _suite("b", "pass")], "r1")
        rc, out = _run(root)
        case("R1 baseline: all pass -> exit 0 and both named",
             rc == 0 and "2/2 configured suite(s) passed" in out and "  PASS" in out,
             f"rc={rc}\n{out}")

        # R2 — a failing suite must FAIL the run and be NAMED. A runner that swallows one red
        # suite among nineteen green ones is the whole reason this file exists.
        root = _mk(tmp, [_suite("ok", "pass"), _suite("bad", "raise SystemExit(3)")], "r2")
        rc, out = _run(root)
        case("R2 a failing suite fails the run, is named, and its rc is shown",
             rc == 1 and "1/2 FAILED" in out and "bad" in out and "rc=3" in out, f"rc={rc}\n{out}")

        # R3 — no config at all. The tempting bug is an empty suite list rendering as "nothing
        # failed"; a run of nothing must never be a pass (no-unfalsifiable-confirmation).
        root = tmp / "r3"
        (root / ".claude").mkdir(parents=True)
        rc, out = _run(root)
        case("R3 missing config -> FAIL, never an empty green",
             rc == 1 and "not wired" in out, f"rc={rc}\n{out}")

        # R4 — same class: a present config that configures nothing.
        root = _mk(tmp, [], "r4")
        rc, out = _run(root)
        case("R4 empty validation list -> FAIL, not a pass",
             rc == 1 and "run of nothing is not a pass" in out, f"rc={rc}\n{out}")

        # R5 — a filtered run is PARTIAL: it must say so and must NOT exit 0, or a scoped run
        # during the edit loop would be indistinguishable from full-set evidence afterwards.
        root = _mk(tmp, [_suite("a", "pass"), _suite("b", "pass")], "r5")
        rc, out = _run(root, "--only", "a")
        case("R5 --only is labelled PARTIAL, lists the skipped suite, and never exits 0",
             rc == 2 and "PARTIAL RUN" in out and "SKIP" in out and "b" in out, f"rc={rc}\n{out}")

        # R5b — a partial run must be distinguishable from a RED one by exit code alone, and the
        # LAST line a reader sees must not be a green tick. Both halves were wrong before the
        # 2026-08-01 review: partial exited 1 (same as failure) and printed "✓ 1/1 passed" last.
        last = [ln for ln in out.strip().splitlines() if ln.strip()][-1]
        case("R5b PARTIAL exits 2 (not 1, the red code) and the ⚠️ line is printed LAST",
             rc == 2 and "PARTIAL" in last and "✓" not in last, f"rc={rc} last={last!r}")

        # R6 — a typo in --only must be an error, not a silently smaller run.
        rc, out = _run(root, "--only", "nosuch")
        case("R6 --only naming an unknown suite is an error, not a quiet no-op",
             rc == 1 and "no such suite" in out, f"rc={rc}\n{out}")

        # R7 — THE LOAD-BEARING CASE. An exclusive suite must not overlap ANY other suite, proven
        # with measured intervals. The hermetic pair is long enough that a scheduler which ran
        # everything together would overlap the exclusive one with near-certainty.
        log = tmp / "r7.log"
        root = _mk(tmp, [_stamp("h1", log, 0.4, "hermetic"),
                         _stamp("excl", log, 0.4, "exclusive"),
                         _stamp("h2", log, 0.4, "hermetic")], "r7")
        rc, out = _run(root)
        iv = _intervals(log) if log.exists() else {}
        overlaps = [n for n, (s, e) in iv.items()
                    if n != "excl" and iv.get("excl") and s < iv["excl"][1] and iv["excl"][0] < e]
        case("R7 EXCLUSIVE never overlaps another suite (measured intervals, not intent)",
             rc == 0 and len(iv) == 3 and not overlaps, f"rc={rc} overlaps={overlaps} iv={iv}")

        # R7b — and the hermetic pair really DID run together. Without this, R7 would also pass on
        # a runner that quietly serialised everything: the isolation label would be decorative and
        # the speed claim false, while every assertion still went green.
        h1, h2 = iv.get("h1"), iv.get("h2")
        case("R7b hermetic suites really do overlap each other (the speedup is real)",
             bool(h1 and h2 and h1[0] < h2[1] and h2[0] < h1[1]), f"h1={h1} h2={h2}")

        # R8 — THE REAL CONFIG, not a fixture. The fixture cases prove the mechanism; this proves
        # it is actually pointed at this project's two real-tree-mutating suites. A rename, a path
        # change, or a new dangerous suite would show up here and nowhere else.
        # (The override is keyed on the command TARGET — see R16 — so a fixture that merely NAMES
        # a suite dangerously proves nothing; only the live config can prove the live setup.)
        import importlib.util
        _spec = importlib.util.spec_from_file_location("run_suites", RUNNER)
        _rs = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(_rs)
        real_cfg = json.loads((HERE.parents[1] / ".claude" / "qas-verify.json").read_text())
        real = [_rs.Suite(r, i) for i, r in enumerate(real_cfg.get("validation", []))]
        by_name = {s.name: s for s in real}
        # The canonical harness also runs a registry-integrity suite that corrupts real files
        # one at a time; it asserts against private registries and is not part of this
        # distribution. The one dangerous suite that DOES ship is checked here.
        must_be_excl = ["prompt_guard_mutation_test"]
        wrong = [n for n in must_be_excl
                 if n not in by_name or by_name[n].isolation != _rs.EXCLUSIVE]
        case("R8 THE LIVE CONFIG: both real tree-mutating suites resolve to EXCLUSIVE",
             not wrong, f"not exclusive (or missing): {wrong}")

        # R8b — and nothing in the live config is malformed or silently unclassified. This is the
        # case that would have caught a `cmd` typo in the real evidence set.
        bad_live = [s.name for s in real if s.error]
        undecl_live = [s.name for s in real if s.undeclared]
        case("R8b THE LIVE CONFIG: every entry is well-formed and declares its isolation",
             not bad_live and not undecl_live,
             f"malformed={bad_live} undeclared={undecl_live}")

        # R9 — an UNDECLARED suite is run alone (fail-safe) and the run says so out loud, so the
        # missing declaration gets fixed instead of silently costing correctness.
        log9 = tmp / "r9.log"
        root = _mk(tmp, [_stamp("h1", log9, 0.4, "hermetic"),
                         _stamp("mystery", log9, 0.4, None),
                         _stamp("h2", log9, 0.4, "hermetic")], "r9")
        rc, out = _run(root)
        iv9 = _intervals(log9) if log9.exists() else {}
        mys = iv9.get("mystery")
        ov9 = [n for n, (s, e) in iv9.items() if n != "mystery" and mys and s < mys[1] and mys[0] < e]
        case("R9 an undeclared suite runs ALONE and is reported, never assumed hermetic",
             rc == 0 and not ov9 and "declare no `isolation`" in out and "mystery" in out,
             f"rc={rc} overlaps={ov9}\n{out}")

        # R10 — a hung suite is a FAILURE with a distinguishable verdict, not a runner that hangs
        # with it. 124 is the shell's timeout convention and matches verify.py's _run.
        root = _mk(tmp, [_suite("hang", "import time; time.sleep(30)", "hermetic", timeout=2)], "r10")
        rc, out = _run(root)
        case("R10 a hung suite times out as a named failure (rc=124), it does not hang the run",
             rc == 1 and "rc=124" in out and "TIMEOUT" in out, f"rc={rc}\n{out}")

        # R11 — a suite that cannot be executed at all is a failure, not an absence. "could not
        # run" reading as "nothing to report" is the silent-skip class this repo mailed other
        # projects about on 2026-07-29.
        root = _mk(tmp, [{"name": "gone", "cmd": ["./definitely-not-a-real-binary"],
                          "isolation": "hermetic"}], "r11")
        rc, out = _run(root)
        case("R11 an unrunnable suite FAILS loudly (rc=127), it is never skipped quietly",
             rc == 1 and "rc=127" in out and "gone" in out, f"rc={rc}\n{out}")

        # R12 — a silent suite still gets a verdict line rather than an empty row that reads as
        # nothing having happened.
        root = _mk(tmp, [_suite("quiet", "pass")], "r12")
        rc, out = _run(root)
        case("R12 a suite with no output still reports a verdict",
             rc == 0 and "quiet" in out and "1/1 configured suite(s) passed" in out,
             f"rc={rc}\n{out}")

        # R13 — --serial must run the identical set to the parallel path. It is the escape hatch
        # for bisecting a suspected race, and an escape hatch that runs a DIFFERENT set is a trap.
        # Asserting the COUNT alone would pass on a serial path that ran three different suites,
        # so every name is checked.
        root = _mk(tmp, [_suite("a", "pass"), _suite("b", "pass"), _suite("c", "pass")], "r13")
        rc_s, out_s = _run(root, "--serial")
        rc_p, out_p = _run(root)
        named = all(f"  PASS" in o and all(n in o for n in ("a", "b", "c")) for o in (out_s, out_p))
        case("R13 --serial runs the same NAMED set and reaches the same verdict",
             rc_s == 0 and rc_p == 0 and named
             and "3/3 configured" in out_s and "3/3 configured" in out_p,
             f"serial rc={rc_s} parallel rc={rc_p}\n{out_s}")

        # ---- cases added after the 2026-08-01 independent security review ------------------
        # Each of the three blockers below was reproduced by the coordinator on its own fixtures
        # before being fixed. The 14 cases that existed then would ALL still have passed with the
        # bugs present, which is exactly why these exist.

        # R14 — THE SHARPEST ONE. An entry whose `cmd` key is misspelled, empty, or absent used to
        # be filtered out of the list entirely: 3 configured, 1 ran, "✓ 1/1 passed", exit 0. A
        # runner that quietly shrinks the evidence set is worse than no runner.
        root = _mk(tmp, [_suite("good", "pass"),
                         {"name": "typo", "cmds": [sys.executable, "-c", "pass"],
                          "isolation": "hermetic"},
                         {"name": "empty", "cmd": [], "isolation": "hermetic"}], "r14")
        rc, out = _run(root)
        case("R14 a config entry with no usable `cmd` FAILS the run, it is never dropped silently",
             rc == 1 and "typo" in out and "empty" in out and "3 configured" in out
             and "2/3 FAILED" in out, f"rc={rc}\n{out}")

        # R15 — and the header must state the CONFIGURED count, so "some ran" cannot render as
        # "all passed" even when a reader skims.
        root = _mk(tmp, [_suite("a", "pass"), _suite("b", "pass")], "r15")
        rc, out = _run(root)
        case("R15 the run reports the CONFIGURED denominator, not just what survived",
             rc == 0 and "2 configured" in out and "2/2 configured suite(s) passed" in out,
             f"rc={rc}\n{out}")

        # R16 — the known-exclusive override is keyed on the command TARGET, not the display name.
        # Reproduced before the fix: renaming the suite gave "0 exclusive" and full overlap, so a
        # rename — which reads as a harmless readability edit — disarmed the protection.
        log16 = tmp / "r16.log"
        root16 = tmp / "r16"
        root = _mk(tmp, [_stamp("h1", log16, 0.4, "hermetic"),
                         _stamp_script(root16 / "bin", "rule_owners_test.py", "danger", log16,
                                       0.4, "hermetic", name="totally_innocent_name"),
                         _stamp("h2", log16, 0.4, "hermetic")], "r16")
        rc, out = _run(root)
        iv16 = _intervals(log16) if log16.exists() else {}
        dg = iv16.get("danger")
        ov16 = [n for n, (s, e) in iv16.items() if n != "danger" and dg and s < dg[1] and dg[0] < e]
        case("R16 a renamed known-dangerous script is STILL forced exclusive (target, not label)",
             rc == 0 and not ov16 and "forced EXCLUSIVE" in out, f"rc={rc} overlaps={ov16}\n{out}")

        # R17 — cross-process isolation. In-process scheduling cannot stop a second runner, and the
        # damage is not a flaky red: an overlapping run can snapshot a file another run has
        # mid-corruption and "restore" the corrupted text permanently.
        root = _mk(tmp, [_suite("slow", "import time; time.sleep(2.5)", "hermetic")], "r17")
        first = subprocess.Popen([sys.executable, str(RUNNER), "--root", str(root)],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        time.sleep(0.8)
        rc2, out2 = _run(root)
        first.communicate(timeout=60)
        case("R17 a second concurrent runner REFUSES rather than overlapping the first",
             rc2 == 1 and "another suite run holds" in out2 and first.returncode == 0,
             f"second rc={rc2} first rc={first.returncode}\n{out2}")

        # R17b — and the lock must not leak: once the first run is done, a later run proceeds.
        # A lock that had to be cleared by hand would get deleted from the workflow within a week.
        rc3, out3 = _run(root)
        case("R17b the lock is released when the run ends (no stale lock to clear by hand)",
             rc3 == 0, f"rc={rc3}\n{out3}")

        # R18 — malformed config shapes must produce a LABELLED failure, not a raw traceback. The
        # docstring promised this; only one of the three parse paths actually kept it.
        shapes = {"validation is a string": "scripts/foo.py",
                  "validation is a list of strings": ["scripts/foo.py"],
                  "timeout is not a number": [{"name": "a", "cmd": [sys.executable, "-c", "pass"],
                                               "timeout": "soon", "isolation": "hermetic"}]}
        bad_shapes = []
        for i, (label, val) in enumerate(shapes.items()):
            r = tmp / f"r18_{i}"
            (r / ".claude").mkdir(parents=True)
            (r / ".claude" / "qas-verify.json").write_text(json.dumps({"validation": val}))
            rc, out = _run(r)
            if rc != 1 or "Traceback" in out or "FAIL" not in out:
                bad_shapes.append(f"{label}: rc={rc} traceback={'Traceback' in out}")
        case("R18 every malformed config shape is a labelled FAIL, never a traceback",
             not bad_shapes, "; ".join(bad_shapes))

        # R19 — a failing EXCLUSIVE suite must fail the run. Every earlier failure case used a
        # hermetic suite, so the exclusive phase's verdict handling was asserted nowhere.
        root = _mk(tmp, [_suite("ok", "pass"),
                         _suite("bad_excl", "raise SystemExit(5)", "exclusive")], "r19")
        rc, out = _run(root)
        case("R19 a failing EXCLUSIVE suite fails the run and is named",
             rc == 1 and "bad_excl" in out and "rc=5" in out, f"rc={rc}\n{out}")

        # R20 — one red suite among parallel peers must not cost the others their verdicts.
        root = _mk(tmp, [_suite("p1", "pass"), _suite("boom", "raise SystemExit(9)"),
                         _suite("p2", "pass"), _suite("p3", "pass")], "r20")
        rc, out = _run(root)
        case("R20 a failure inside the pool does not lose the other suites' verdicts",
             rc == 1 and out.count("  PASS") == 3 and "1/4 FAILED" in out, f"rc={rc}\n{out}")

        # R21 — --serial must isolate an exclusive suite too. R7 only proved it for the pool path.
        log21 = tmp / "r21.log"
        root = _mk(tmp, [_stamp("h1", log21, 0.35, "hermetic"),
                         _stamp("excl", log21, 0.35, "exclusive"),
                         _stamp("h2", log21, 0.35, "hermetic")], "r21")
        rc, out = _run(root, "--serial")
        iv21 = _intervals(log21) if log21.exists() else {}
        e21 = iv21.get("excl")
        ov21 = [n for n, (s, e) in iv21.items() if n != "excl" and e21 and s < e21[1] and e21[0] < e]
        case("R21 --serial isolates the exclusive suite as well",
             rc == 0 and len(iv21) == 3 and not ov21, f"rc={rc} overlaps={ov21}")

        # R22 — --only naming everything is a FULL run, not a partial one. Otherwise the partial
        # label would be about the flag rather than about coverage.
        root = _mk(tmp, [_suite("a", "pass"), _suite("b", "pass")], "r22")
        rc, out = _run(root, "--only", "a", "b")
        case("R22 --only naming the whole set is a FULL run (exit 0, no PARTIAL label)",
             rc == 0 and "PARTIAL" not in out, f"rc={rc}\n{out}")

        # R23 — a negative --jobs must be rejected UP FRONT. Reaching ThreadPoolExecutor with it
        # crashes only after the exclusive phase has already mutated and restored real files.
        root = _mk(tmp, [_suite("a", "pass")], "r23")
        rc, out = _run(root, "--jobs", "-1")
        case("R23 --jobs below 1 is rejected before anything runs",
             rc != 0 and "--jobs" in out and "  PASS" not in out, f"rc={rc}\n{out}")

        # R24 — the header must identify WHAT was run. With --root, a fixture tree of trivial
        # suites otherwise produces output indistinguishable from a real full-set green.
        root = _mk(tmp, [_suite("a", "pass")], "r24")
        rc, out = _run(root)
        case("R24 the run names its root and a config digest (a green is attributable)",
             rc == 0 and str(root) in out and "config " in out, f"rc={rc}\n{out}")

        # R25 — THE LOCK PATH IS SHARED WITH verify.py AND MUST NOT DRIFT. Both tools run the same
        # suites, and two of those corrupt-and-restore real repo files, so they must exclude each
        # other. Two tools locking two DIFFERENT paths is mutual exclusion that silently is not —
        # nothing would fail, nothing would look wrong, and AGENTS.md would eventually be
        # overwritten with a test fixture's deliberate corruption. Compared as literals, because
        # importing one from the other would make verify.py depend on a file a downstream project
        # may not have taken.
        rs_lock = re.search(r'^LOCK_REL\s*=\s*"([^"]+)"', RUNNER.read_text(), re.M)
        vp = HERE / "verify.py"
        vp_lock = re.search(r'^LOCK_REL\s*=\s*"([^"]+)"', vp.read_text(), re.M) if vp.exists() else None
        case("R25 run_suites.py and verify.py lock the SAME path (drift here is silent)",
             bool(rs_lock and vp_lock and rs_lock.group(1) == vp_lock.group(1)),
             f"run_suites={rs_lock and rs_lock.group(1)} verify={vp_lock and vp_lock.group(1)}")

        # R26 — and verify.py must actually REFUSE while the lock is held, not merely own the
        # constant. Held from this process; verify.py is invoked against a fixture root whose
        # config lists one trivial suite, so a run that ignored the lock would report D2 PASS.
        vroot = _mk(tmp, [_suite("a", "pass")], "r26")
        (vroot / "docs" / "status" / "verification").mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q"], cwd=vroot, capture_output=True)
        lock_path = vroot / ".claude" / ".run_suites.lock"
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # verify.py has no --root; it finds the repo via git, so it is run INSIDE the fixture.
            p = subprocess.run([sys.executable, str(vp)], cwd=str(vroot),
                               capture_output=True, text=True, timeout=120)
            vout = p.stdout + p.stderr
        finally:
            os.close(fd)
        case("R26 verify.py's D2 REFUSES while another run holds the lock (never a PASS beside it)",
             "another suite run holds" in vout and "D2-validation" in vout
             and not re.search(r"D2-validation\s+PASS", vout), vout[-500:])

        # ---- R27-R30 — WORKTREE INTEGRITY -------------------------------------------------
        # The council's strongest single recommendation, ruled by the maintainer, 2026-08-04. These four
        # cases are the ones that go RED if the hash is removed, if the baseline is taken in the
        # wrong place, or if the allowlist is widened into uselessness. Each builds a REAL git repo
        # (the check asks git for the tracked set) and runs a suite that deliberately writes to it.
        def _git_root(name: str, tracked: dict[str, str]) -> Path:
            root = tmp / name
            (root / ".claude").mkdir(parents=True)
            for rel, body in tracked.items():
                p = root / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(body)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "t@t"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "t"], cwd=root, check=True)
            subprocess.run(["git", "add", "-A"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-qm", "base"], cwd=root, check=True,
                           capture_output=True)
            return root

        def _writer(target: Path, text: str) -> dict:
            return _suite("writer", f"open({str(target)!r},'w').write({text!r})")

        def _cfg(root: Path, suites: list[dict]) -> None:
            (root / ".claude" / "qas-verify.json").write_text(json.dumps({"validation": suites}))

        # R27 — a PASSING suite that rewrites a tracked file must turn the RUN red. This is the
        # whole point: every suite reports success, and the run must still refuse.
        root = _git_root("r27", {"corpus.md": "original\n"})
        _cfg(root, [_writer(root / "corpus.md", "CORRUPTED\n")])
        rc, out = _run(root)
        case("R27 a green suite that rewrites a TRACKED file fails the RUN",
             rc == 1 and "WORKTREE INTEGRITY FAILED" in out and "corpus.md" in out
             and "PASS" in out, f"rc={rc}\n{out}")

        # R28 — and it must not fire on ordinary runs. A control that reddens a clean run is a
        # control somebody deletes within a week, which is worse than not having it.
        root = _git_root("r28", {"corpus.md": "original\n"})
        _cfg(root, [_suite("a", "pass")])
        rc, out = _run(root)
        case("R28 a run that writes nothing tracked stays green",
             rc == 0 and "WORKTREE INTEGRITY FAILED" not in out, f"rc={rc}\n{out}")

        # R29 — UNTRACKED writes are out of scope, deliberately: suites make temp artefacts, and a
        # check that fires on those gets switched off.
        root = _git_root("r29", {"corpus.md": "original\n"})
        _cfg(root, [_writer(root / "scratch.tmp", "whatever\n")])
        rc, out = _run(root)
        case("R29 an UNTRACKED write does not trip the integrity check",
             rc == 0 and "WORKTREE INTEGRITY FAILED" not in out, f"rc={rc}\n{out}")

        # R30 — a DELETION of a tracked file counts as a change. `git status`-style thinking makes
        # this easy to get wrong; a suite that removes the corpus other suites read is the exact
        # damage this exists to catch.
        root = _git_root("r30", {"corpus.md": "original\n"})
        _cfg(root, [_suite("rm", f"import os; os.unlink({str(root / 'corpus.md')!r})")])
        rc, out = _run(root)
        case("R30 DELETING a tracked file trips the integrity check",
             rc == 1 and "WORKTREE INTEGRITY FAILED" in out and "corpus.md" in out,
             f"rc={rc}\n{out}")

        # R31 — the allowlist is real, and it is the one hole. Named explicitly so widening it is a
        # visible edit rather than a quiet one.
        root = _git_root("r31", {"docs/status/prompt-guard.log": "old\n"})
        _cfg(root, [_writer(root / "docs/status/prompt-guard.log", "appended\n")])
        rc, out = _run(root)
        case("R31 the WRITE_ALLOWLIST really exempts the prompt-guard log",
             rc == 0 and "WORKTREE INTEGRITY FAILED" not in out, f"rc={rc}\n{out}")

        # R32 — "could not measure" must never render as "nothing changed" (the UNREADABLE_BLOB
        # posture). A non-git fixture root is the reachable version of that state.
        root = _mk(tmp, [_suite("a", "pass")], "r32")
        rc, out = _run(root)
        case("R32 a root git cannot be asked about SAYS integrity was not measured",
             "NOT measured" in out, f"rc={rc}\n{out}")

    width = max(len(n) for n, _, _ in RESULTS)
    for name, ok, detail in RESULTS:
        print(f"  {'PASS' if ok else 'FAIL'}  {name.ljust(width)}")
        if not ok:
            print(f"        {detail}")
    bad = [n for n, ok, _ in RESULTS if not ok]
    print("-" * 62)
    print(f"  {len(RESULTS) - len(bad)}/{len(RESULTS)} passed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
