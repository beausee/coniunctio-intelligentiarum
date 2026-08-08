#!/usr/bin/env python3
"""gate_test.py — prove the verification gate does its job, against a REAL git repo.

WHY THIS SHAPE (the lesson of why-the-tests-passed.md, applied to our own gate)
  The 92%->8.8% failure came from a SELF-ORACLE: the author wrote both the inputs and the expected
  answers, so the test could only confirm the author's assumptions. To avoid repeating that one level
  down, this test does NOT mock git. It builds a throwaway real repository, stages real files, feeds
  the gate the exact JSON Claude Code would send on `PreToolUse`, and asserts on the process EXIT CODE
  the hook returns. The risk-detection and record-parsing under test are exercised end to end against
  real `git diff` output — external behaviour, not a restated assumption.

RUN:  python3 scripts/harness-gates/gate_test.py    (exit 0 = all pass)
"""
from __future__ import annotations

import inspect
import json
import os
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

# Kill the trace stream for the whole suite (subprocesses inherit it): these cases run the
# REAL gate scripts against fixture repos, and fixture verdicts must never enter the real
# trace corpus (scripts/trace/trace.py AOL_TRACE kill-switch, ADR 0012). The suites passing
# with tracing wired is itself the proof the kill-switch bites on the new producer paths.
os.environ["AOL_TRACE"] = "0"

GATE = Path(__file__).resolve().parent / "verification_gate.py"

#: Parameters whose REQUIREDNESS is itself the control, per function. Each name here must exist,
#: be KEYWORD_ONLY, and carry NO default. Asserted by _signature_problems() below.
REQUIRED_KWONLY: dict[str, tuple[str, ...]] = {
    "_one_record_problems": ("learning_adopted", "detector_hits", "classes"),
    "_record_problems": ("detector_hits", "classes"),
}

#: The same three names are GOVERNING wherever they appear, in either signature — so adding
#: `learning_adopted` to `_record_problems` later cannot smuggle in a permissive default through a
#: function this table did not happen to list it under.
GOVERNING = ("learning_adopted", "detector_hits", "classes")

SIGNATURE_WHY = """
  WHY THIS CASE EXISTS — read before "fixing" it by loosening the signature.

  Each of these parameters GOVERNS A CHECK. Give one a default and the check does not disappear
  loudly; it disappears QUIETLY, for every caller that forgets the argument, and the caller most
  likely to forget is the one written next year by someone who never read this file. That has now
  happened twice in this repo, in consecutive review rounds, at the same call site:
    * round 4 / F1 — `classes=None` meant "skip the failure-class check". push_gate inherited the
      default and the field went unenforced on exactly the paths push_gate exists to backstop.
    * round 5 / H2 — `detector_hits=None` meant "skip the detector real-input check", and rotted
      the same way one round later.
  The remedy was to make both REQUIRED, with SkipCheck("why") as the only way to decline.

  AND THE REMEDY HAD NO ORACLE. Round 6's mutant campaign (2026-08-04) reverted that signature and
  every one of the seven mapped suites stayed GREEN, because every CURRENT caller already passes
  keywords. A behavioural test cannot see this: the defect is not in what the code does today, it
  is in what the next caller will be ALLOWED to do. So the assertion is STATIC — it reads the
  signature with inspect, not the behaviour with a fixture.

  If you are here because this case went red: do not add the default back. Either the parameter
  moved (update REQUIRED_KWONLY in the same commit and say why in the record), or someone has
  re-opened the round-4/round-5 hole.
"""


def _signature_problems(vg) -> list[str]:
    """Every way the record-check signatures have gone permissive. Empty list = the control holds.

    A STRUCTURAL oracle, deliberately: see SIGNATURE_WHY. It answers "can a future caller omit
    this?", which no fixture can ask, because every fixture is written by someone who remembers.

    Three distinct regressions are caught, and they are not the same mistake:
      * the parameter is GONE            — the check can no longer be supplied at all;
      * the parameter is POSITIONAL      — a caller can fill the wrong check's slot by position,
                                           silently, and the two sets involved (detector_hits and
                                           the risky-file set) are both `set[str]`, so nothing
                                           downstream would object;
      * the parameter has a DEFAULT      — forgetting it looks exactly like a check that ran.
    A missing FUNCTION is a failure too, not a vacuous pass: an oracle that quietly asserts nothing
    when its subject is renamed is the "unfalsifiable amber" this whole review program is about.
    """
    problems: list[str] = []
    for fname, must in REQUIRED_KWONLY.items():
        fn = getattr(vg, fname, None)
        if fn is None:
            problems.append(f"verification_gate.{fname} does not exist — the oracle cannot assert "
                            "anything about it, so it fails rather than passing vacuously")
            continue
        params = inspect.signature(fn).parameters
        for pname in must:
            if pname not in params:
                problems.append(f"{fname}: required parameter {pname!r} is GONE — the check it "
                                "governs can no longer even be supplied")
        for pname in GOVERNING:
            p = params.get(pname)
            if p is None:
                continue
            if p.kind is not inspect.Parameter.KEYWORD_ONLY:
                problems.append(
                    f"{fname}: {pname!r} is {p.kind.name}, not KEYWORD_ONLY — a positional slot "
                    "lets a caller fill the wrong check's argument by position")
            if p.default is not inspect.Parameter.empty:
                problems.append(
                    f"{fname}: {pname!r} has default {p.default!r} — a permissive default silently "
                    "disables the check for every caller that forgets it (round-4/round-5 H2)")
    return problems


def _today() -> str:
    """Today, ISO. The gate rejects records older than record_max_age_days, so fixtures that
    are SUPPOSED to pass must be dated now — hardcoding a date would rot the suite."""
    return date.today().isoformat()


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True,
                   capture_output=True, text=True)


def _make_repo(tmp: Path, enabled: bool = True) -> Path:
    repo = tmp
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@t.t")
    _git(repo, "config", "user.name", "t")
    (repo / ".claude").mkdir(parents=True, exist_ok=True)
    (repo / ".claude" / "harness-gates.json").write_text(
        json.dumps({"enabled": enabled, "verification_dir": "docs/status/verification"})
    )
    (repo / "README.md").write_text("hello\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")
    return repo


def _run_gate(repo: Path, command: str) -> int:
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    proc = subprocess.run(
        [sys.executable, str(GATE)],
        input=payload, capture_output=True, text=True, cwd=str(repo),
    )
    return proc.returncode


def main() -> None:
    results: list[tuple[str, bool]] = []

    def check(name: str, got: int, want: int) -> None:
        results.append((name, got == want))

    # Each scenario gets a fresh repo so state never leaks between cases.
    with tempfile.TemporaryDirectory() as d1:
        repo = _make_repo(Path(d1))
        (repo / "notes.txt").write_text("just docs\n")
        _git(repo, "add", "notes.txt")
        check("clean commit passes silently", _run_gate(repo, 'git commit -m "docs"'), 0)

    with tempfile.TemporaryDirectory() as d2:
        repo = _make_repo(Path(d2))
        (repo / ".claude" / "settings.json").write_text("{}\n")
        _git(repo, "add", ".claude/settings.json")
        check("risk commit, no record, BLOCKED", _run_gate(repo, 'git commit -m "wire hook"'), 2)

    with tempfile.TemporaryDirectory() as d3:
        repo = _make_repo(Path(d3))
        (repo / ".claude" / "settings.json").write_text("{}\n")
        vdir = repo / "docs" / "status" / "verification"
        vdir.mkdir(parents=True, exist_ok=True)
        (vdir / "hook.json").write_text(json.dumps(
            {"diff": "wire the gate hook in .claude/settings.json", "checks": ["security-gate"],
             "evidence": "gate_test.py", "date": _today()}))
        _git(repo, "add", "-A")
        check("risk commit WITH a BOUND record passes", _run_gate(repo, 'git commit -m "wire hook"'), 0)

    # ---- anti-rubber-stamp binding (closed 2026-07-25) -------------------------------------
    # v1 accepted any well-formed record for any diff. These four cases are the difference
    # between evidence and paperwork; the first is the exact shape that used to sail through.
    with tempfile.TemporaryDirectory() as d3a:
        repo = _make_repo(Path(d3a))
        (repo / ".claude" / "settings.json").write_text("{}\n")
        vdir = repo / "docs" / "status" / "verification"
        vdir.mkdir(parents=True, exist_ok=True)
        (vdir / "other.json").write_text(json.dumps(
            {"diff": "an entirely different piece of work", "checks": ["ran the suite"],
             "evidence": "pytest", "date": _today()}))
        _git(repo, "add", "-A")
        check("RUBBER STAMP: well-formed record that never names the risk file is BLOCKED",
              _run_gate(repo, 'git commit -m "wire hook"'), 2)

    with tempfile.TemporaryDirectory() as d3b:
        repo = _make_repo(Path(d3b))
        (repo / ".claude" / "settings.json").write_text("{}\n")
        vdir = repo / "docs" / "status" / "verification"
        vdir.mkdir(parents=True, exist_ok=True)
        (vdir / "stale.json").write_text(json.dumps(
            {"diff": "covers .claude/settings.json", "checks": ["security-gate"],
             "evidence": "gate_test.py", "date": "2020-01-01"}))
        _git(repo, "add", "-A")
        check("STALE: a record dated long ago cannot vouch for today's diff",
              _run_gate(repo, 'git commit -m "wire hook"'), 2)

    with tempfile.TemporaryDirectory() as d3c:
        repo = _make_repo(Path(d3c))
        (repo / ".claude" / "settings.json").write_text("{}\n")
        vdir = repo / "docs" / "status" / "verification"
        vdir.mkdir(parents=True, exist_ok=True)
        (vdir / "noev.json").write_text(json.dumps(
            {"diff": "covers .claude/settings.json", "checks": ["looks fine"],
             "evidence": "", "date": _today()}))
        _git(repo, "add", "-A")
        check("NO EVIDENCE: a record that names no command it ran is BLOCKED",
              _run_gate(repo, 'git commit -m "wire hook"'), 2)

    with tempfile.TemporaryDirectory() as d3d:
        repo = _make_repo(Path(d3d))
        (repo / ".claude" / "settings.json").write_text("{}\n")
        vdir = repo / "docs" / "status" / "verification"
        vdir.mkdir(parents=True, exist_ok=True)
        (vdir / "base.json").write_text(json.dumps(
            {"diff": "reviewed settings.json by basename", "checks": ["security-gate"],
             "evidence": "gate_test.py", "date": _today()}))
        _git(repo, "add", "-A")
        check("BASENAME is enough — a record need not repeat full paths",
              _run_gate(repo, 'git commit -m "wire hook"'), 0)

    with tempfile.TemporaryDirectory() as d4:
        repo = _make_repo(Path(d4))
        (repo / "auth.py").write_text("# auth\n")
        _git(repo, "add", "auth.py")
        check("risk commit WITH [gate-ok] tag passes",
              _run_gate(repo, 'git commit -m "auth change [gate-ok: reviewed live]"'), 0)

    with tempfile.TemporaryDirectory() as d5:
        repo = _make_repo(Path(d5), enabled=False)
        (repo / ".claude" / "settings.json").write_text("{}\n")
        _git(repo, "add", ".claude/settings.json")
        check("disabled config -> inert (passes)", _run_gate(repo, 'git commit -m "x"'), 0)

    with tempfile.TemporaryDirectory() as d6:
        repo = _make_repo(Path(d6))
        (repo / ".claude" / "settings.json").write_text("{}\n")
        _git(repo, "add", ".claude/settings.json")
        check("non-commit bash is ignored", _run_gate(repo, "ls -la && echo hi"), 0)

    with tempfile.TemporaryDirectory() as d7:
        repo = _make_repo(Path(d7))
        # a tracked risk file modified but NOT staged, committed via -am (stages at commit time)
        (repo / "secrets").mkdir(exist_ok=True)
        (repo / "secrets" / "ms.env").write_text("A=1\n")
        _git(repo, "add", "-A"); _git(repo, "commit", "-q", "-m", "add secret file")
        (repo / "secrets" / "ms.env").write_text("A=2\n")  # modify, do not stage
        check("git commit -am catches tracked-modified risk file",
              _run_gate(repo, 'git commit -am "tweak"'), 2)

    with tempfile.TemporaryDirectory() as d8:
        repo = _make_repo(Path(d8))
        (repo / "secrets").mkdir(exist_ok=True)
        (repo / "secrets" / "p.env").write_text("A=1\n")
        _git(repo, "add", "-A"); _git(repo, "commit", "-q", "-m", "add secret")
        (repo / "secrets" / "p.env").write_text("A=2\n")  # modify, do NOT stage
        check("git commit <pathspec> (unstaged) is caught (hardening case)",
              _run_gate(repo, 'git commit -m "tweak" secrets/p.env'), 2)

    with tempfile.TemporaryDirectory() as d9:
        repo = _make_repo(Path(d9))
        (repo / "notes.txt").write_text("x\n"); _git(repo, "add", "notes.txt")
        check("-m value is not mistaken for a pathspec",
              _run_gate(repo, 'git commit -m "secrets/thing discussed"'), 0)

    with tempfile.TemporaryDirectory() as d10:
        repo = _make_repo(Path(d10))
        (repo / ".claude" / "settings.json").write_text("{}\n")  # unstaged risk file
        check("git add -A && git commit (stage-in-same-cmd) is caught (F1b)",
              _run_gate(repo, 'git add -A && git commit -m "wire"'), 2)

    with tempfile.TemporaryDirectory() as d11:
        repo = _make_repo(Path(d11))
        (repo / "notes.txt").write_text("x\n")  # unstaged, non-risk
        check("git add -A && git commit with only clean files passes",
              _run_gate(repo, 'git add -A && git commit -m "docs"'), 0)

    # --- F2: commit via alias / quote-split / simple variable must all be caught ---------------
    with tempfile.TemporaryDirectory() as d12:
        repo = _make_repo(Path(d12))
        _git(repo, "config", "alias.ci", "commit")
        (repo / ".claude" / "settings.json").write_text("{}\n")
        _git(repo, "add", ".claude/settings.json")
        check("F2 alias: git ci (->commit) risk, no record, BLOCKED",
              _run_gate(repo, 'git ci -m "wire"'), 2)

    with tempfile.TemporaryDirectory() as d13:
        repo = _make_repo(Path(d13))
        (repo / ".claude" / "settings.json").write_text("{}\n")
        _git(repo, "add", ".claude/settings.json")
        check('F2 quote-split: git "com""mit" risk, no record, BLOCKED',
              _run_gate(repo, 'git "com""mit" -m "wire"'), 2)

    with tempfile.TemporaryDirectory() as d14:
        repo = _make_repo(Path(d14))
        (repo / ".claude" / "settings.json").write_text("{}\n")
        _git(repo, "add", ".claude/settings.json")
        check("F2 var-split: c=commit; git $c risk, no record, BLOCKED",
              _run_gate(repo, 'c=commit; git $c -m "wire"'), 2)

    with tempfile.TemporaryDirectory() as d15:
        repo = _make_repo(Path(d15))
        _git(repo, "config", "alias.ci", "commit")
        (repo / "notes.txt").write_text("x\n"); _git(repo, "add", "notes.txt")
        check("F2 no false-block: git ci (alias) with only clean files passes",
              _run_gate(repo, 'git ci -m "docs"'), 0)

    # --- Neighbour-flag bleed (found in real use) ---
    # The help/dry-run exclusion scanned the WHOLE token list, so an unrelated command in the same
    # compound could speak for the commit: `git commit -m x && du -h .git` read as `git commit -h`
    # and took the not-a-commit path — silently, unlogged. These cases assert the SHELL's behaviour
    # rather than the design's assumptions, which is precisely why the previous suite stayed green
    # while the bypass was live (docs/design/why-tests-pass-but-tools-are-weak.md).
    with tempfile.TemporaryDirectory() as d16:
        repo = _make_repo(Path(d16))
        (repo / ".env").write_text("SECRET=x\n")          # risk-triggering file, no record
        _git(repo, "add", "-A")
        check("neighbour -h must NOT disarm the gate (git commit ... && du -h .git)",
              _run_gate(repo, 'git commit -m "x" && du -h .git'), 2)
        check("neighbour -h in a second form (... && ls -h)",
              _run_gate(repo, 'git commit -m "x" && ls -h'), 2)

    with tempfile.TemporaryDirectory() as d17:
        repo = _make_repo(Path(d17))
        (repo / "notes.txt").write_text("x\n"); _git(repo, "add", "notes.txt")
        check("a REAL `git commit -h` is still excluded (no false block)",
              _run_gate(repo, "git commit -h"), 0)
        check("a REAL --dry-run is still excluded (no false block)",
              _run_gate(repo, 'git commit --dry-run -m "x"'), 0)

    # --- THE REQUIRED KEYWORD ARGUMENTS (round-5 council, unanimous; ruled by the maintainer, 2026-08-04) ---
    # These are the only cases in the harness that drive _one_record_problems directly, and they
    # exist because the defect they guard is INVISIBLE from the outside: every current caller
    # supplies both arguments, so deleting the guard changes no gate's behaviour today and every
    # suite stays green. The guard is for the FIFTH consumer, written later by someone who does not
    # know this history — the same someone push_gate's author was, twice, in consecutive rounds.
    #
    # The rule: `detector_hits` and `classes` are required, None is a TypeError, and a caller who
    # genuinely cannot supply one passes SkipCheck("why") — which comes back in the verdict and is
    # printed. A skipped check must never render the same as a check that ran.
    def check_bool(name: str, ok: bool) -> None:
        results.append((name, bool(ok)))

    sys.path.insert(0, str(GATE.parent))
    import verification_gate as vg              # noqa: E402  (deliberately late: see above)

    bound = {"diff": "touched auth.py", "checks": ["ran it"], "evidence": "gate_test.py",
             "date": _today(), "failure_class": "none",
             "expectation": "the loader stops trusting its own output once this lands"}
    ctx = dict(learning_adopted=False, detector_hits=set(),
               classes=vg.FailureClassRegistry(False, None, None))

    v = vg._one_record_problems(bound, {"auth.py"}, 3, **ctx)
    check_bool("a bound record produces no problems and no skips",
               not v.problems and v.skipped == () and v.note() == "")

    for arg in ("detector_hits", "classes"):
        try:
            vg._one_record_problems(bound, set(), 3, **{**ctx, arg: None})
            check_bool(f"{arg}=None RAISES rather than silently skipping the check", False)
        except TypeError:
            check_bool(f"{arg}=None RAISES rather than silently skipping the check", True)

    for arg, label in (("detector_hits", "detector real-input"), ("classes", "failure_class")):
        v = vg._one_record_problems(bound, set(), 3,
                                    **{**ctx, arg: vg.SkipCheck("a stated reason")})
        check_bool(f"an explicit SkipCheck on {arg} is RECORDED in the verdict, never silent",
                   not v.problems and len(v.skipped) == 1
                   and label in v.skipped[0] and "a stated reason" in v.skipped[0]
                   and "CHECK SKIPPED" in v.note())

    # An EMPTY detector set is a real answer ("this diff touches no detector"), NOT a skip — the
    # distinction the sentinel exists to make. It must run the check and disclose nothing.
    v = vg._one_record_problems(bound, set(), 3, **{**ctx, "detector_hits": set()})
    check_bool("an EMPTY detector set runs the check and is not a skip",
               not v.problems and v.skipped == ())
    # ...and with a real detector hit, the same record now fails for the right reason.
    v = vg._one_record_problems(bound, set(), 3, **{**ctx, "detector_hits": {"tools/scan.sh"}})
    check_bool("a detector hit with no real_input IS a problem, not a skip",
               any("real_input" in p for p in v.problems) and v.skipped == ())

    # RecordVerdict must stay falsy-when-clean: `if not verdict:` is what a call site missed during
    # the round-5 refactor would evaluate, and it has to fail toward BLOCKING.
    check_bool("RecordVerdict is falsy only when there are no problems",
               not vg.RecordVerdict([], ()) and bool(vg.RecordVerdict(["x"], ())))

    # --- STATIC ORACLE: the SIGNATURE is the control (round 6, 2026-08-04) ------------------
    # The cases just above prove the guard BEHAVES correctly when it is there. This one proves it
    # is STILL REQUIRED — the property round 6 reverted with every suite staying green. See
    # SIGNATURE_WHY / _signature_problems for the full argument; it is printed on failure so the
    # person who broke it does not have to come looking for this comment.
    sig_problems = _signature_problems(vg)
    if sig_problems:
        print(SIGNATURE_WHY)
        print("  VIOLATIONS:")
        for p in sig_problems:
            print(f"    - {p}")
        print()
    check_bool("STATIC: detector_hits/classes/learning_adopted stay REQUIRED keyword-only "
               "(a permissive default silently disables a check — round-4/round-5 H2)",
               not sig_problems)

    # --- THE SHARED RECORD-PATH PREDICATE (round 6: one shape, four sites) ------------------
    # `is_record_path` is the single definition behind the pre-tool-use gate, the commit-msg gate,
    # the pre-push re-scan and the learning harvest. Round 6 mutated the private copy each of them
    # used to carry (m0095/m0114/m0142/m0163) and no suite noticed, at any of the four. These are
    # the unit cases; each caller additionally has a fixture case in its own suite, because a
    # predicate that is correct and not CALLED is the same defect wearing a green tick.
    VDIR = "docs/status/verification"
    for path, want, why in (
        (f"{VDIR}/2026-08-05-work.json", True,
         "the correct case: a .json inside the verification dir IS a record candidate"),
        ("package.json", False,
         "a staged .json OUTSIDE the verification dir is NOT evidence (else any commit "
         "can vouch for itself with a lockfile it was adding anyway)"),
        (f"{VDIR}/README.md", False,
         "a staged non-.json INSIDE the verification dir is NOT a record"),
        (f"{VDIR}-archive/old.json", False,
         "a SIBLING directory that merely starts with the same name is not the verification dir"),
        (f"{VDIR}/sub/deep.json", True,
         "records nested below the verification dir still count"),
    ):
        check_bool(f"is_record_path({path!r}) is {want} — {why}",
                   vg.is_record_path(path, VDIR) is want)
    check_bool("is_record_path normalises a trailing slash in the configured dir",
               vg.is_record_path(f"{VDIR}/r.json", VDIR + "/") is True)

    # ...and the FILTER IS ACTUALLY APPLIED. This is the half that a predicate test cannot reach:
    # m0114 left the predicate alone and dropped the `continue`, so every staged file became a
    # record candidate. A perfectly-formed record parked at a NON-record path must therefore buy
    # nothing — the gate must still report that no record is part of this commit.
    with tempfile.TemporaryDirectory() as d9:
        root = Path(d9)
        (root / "package.json").write_text(json.dumps(
            {"diff": "touches auth.py", "checks": ["ran it"], "evidence": "gate_test.py",
             "date": _today(), "failure_class": "none",
             "expectation": "a record at a non-record path buys nothing"}))
        probs = vg._record_problems(root, {"package.json", "auth.py"}, {"auth.py"},
                                    VDIR, 3, detector_hits=set(), detector_floor=1,
                                    classes=vg.FailureClassRegistry(False, None, None))
        check_bool("a well-formed record at a NON-record path is not counted as a record",
                   bool(probs) and any("no verification record" in p for p in probs))

    print("\nverification gate — proof run")
    print("-" * 52)
    passed = 0
    for name, ok in results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        passed += ok
    print("-" * 52)
    print(f"  {passed}/{len(results)} passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
