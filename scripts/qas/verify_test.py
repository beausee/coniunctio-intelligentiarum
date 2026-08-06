#!/usr/bin/env python3
"""verify_test.py — mutation tests for the mechanical Definition-of-Done verifier.

House rule (differential-testing-vs-external-oracle, the strategy-repertoire design note): the same seat wrote verify.py and
this suite, so the suite's job is NOT to show the verifier passing — it is to PROVE EVERY CHECK CAN
FAIL. A check that cannot fail reports safety it does not provide (the rule_owners_test lesson,
2026-07-25: the first version of that guard could never fire).

Fixture: a throwaway git repo per case (mkdtemp), with a minimal .claude/qas-verify.json whose only
validation command is `true`-shaped — so suite runs are instant and each case controls exactly one
variable. Real repo suites are NOT run from here (verify.py runs THEM in production; running them
from inside this test would recurse).

Cases (id → the defect it must catch):
  M1  clean tree, no changes            → exit 0 (PASS baseline; D1/D3 SKIP on empty set)
  M2  ordinary change, all green        → exit 2 (NEEDS-OWNER: acceptance judgment is honest, never PASS)
  M3  validation suite exits 1          → exit 1, D2 FAIL
  M4  risk file changed, no record      → exit 1, D1+D3 FAIL
  M5  risk file + FRESH record naming it→ D3 PASS, D1 NEEDS-OWNER (record binds, judgment remains)
  M6  risk file + STALE record          → exit 1 (freshness is enforced, not decorative)
  M7  secret string in added lines      → exit 1, D4 FAIL (and the VALUE is not echoed)
  M8  new .py without module docstring  → exit 1, D7 FAIL
  M9  ⛔ STOP marker in added lines     → D9 NEEDS-OWNER
  M10 missing config                    → exit 1 loudly (never green-by-default; silent-capture class)
  M11 big change, no planning/status    → D8 NEEDS-OWNER
  M12 binding record + same-date neighbour → the binding one is FOUND (no false FAIL on sort order)
  M12b fresh record that binds nothing  → still FAIL (no false PASS from an unrelated record)
  M12c two binding records              → the one COVERING MOST of the change wins, not sort order
  M12d class sentence names a risk file → does NOT discharge coverage (_coverage_blob)
  M12e/e2 failure_class missing/present → binds only with the field (FC-011 across consumers)
  M12f/f2 expectation missing/present   → same, for the learning-loop field
  H1a  record dated 2099-01-01          → does NOT bind (the private judge's sign error, round 5)
  H1b  empty `checks`                   → does NOT bind (the private judge never looked)
  H1c  empty `evidence`                 → does NOT bind (ditto)
  H1d/d2 partial vs full coverage       → PARTIAL no longer binds; the owner-ruled tightening
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

# Kill the trace stream for this suite (subprocesses inherit it): these cases drive REAL producers,
# and fixture events must never enter the real trace corpus (scripts/trace/trace.py AOL_TRACE
# kill-switch, ADR 0012). MEASURED 2026-08-05 by running all 22 suites against a redirected sink:
# this file was one of THREE that emitted without the switch — 23 rows per run — and rank 31's
# entry named only two of the three. trace.py's _origin() now stamps such rows `fixture` even when
# the switch is forgotten; this line is the stronger form, which is to emit nothing at all.
os.environ["AOL_TRACE"] = "0"


VERIFY = Path(__file__).resolve().parent / "verify.py"
RESULTS: list[tuple[str, bool, str]] = []


def sh(cwd: Path, *args: str) -> None:
    subprocess.run(args, cwd=str(cwd), check=True, capture_output=True, text=True)


def make_repo() -> Path:
    root = Path(tempfile.mkdtemp(prefix="qasverify-"))
    sh(root, "git", "init", "-q")
    sh(root, "git", "config", "user.email", "t@t")
    sh(root, "git", "config", "user.name", "t")
    (root / ".claude").mkdir()
    (root / ".claude/qas-verify.json").write_text(json.dumps({
        "validation": [{"name": "ok", "cmd": ["python3", "-c", "pass"], "timeout": 30}],
        "golden_command": None, "ai_paths": [], "not_applicable": ["ui"],
        "record_max_age_days": 3, "significant_files": 6,
    }))
    (root / "base.txt").write_text("base\n")
    sh(root, "git", "add", "-A")
    sh(root, "git", "commit", "-qm", "base")
    return root


def run_verify(root: Path) -> tuple[int, dict]:
    p = subprocess.run([sys.executable, str(VERIFY), "--json"], cwd=str(root),
                       capture_output=True, text=True, timeout=120)
    rep = {}
    for line in reversed(p.stdout.splitlines()):
        if line.startswith("{"):
            rep = json.loads(line)
            break
    return p.returncode, rep


def case(name: str, ok: bool, detail: str) -> None:
    RESULTS.append((name, ok, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}: {detail}")


def main() -> int:
    # M1 clean tree
    r = make_repo()
    rc, rep = run_verify(r)
    case("M1-clean-tree", rc == 0, f"rc={rc} (want 0)")

    # M2 ordinary change → honest NEEDS-OWNER, never PASS
    r = make_repo()
    (r / "note.md").write_text("hello\n")
    rc, rep = run_verify(r)
    case("M2-honest-needs-owner", rc == 2 and rep["checks"]["D1-acceptance-evidence"]["verdict"] == "NEEDS-OWNER",
         f"rc={rc} (want 2)")

    # M3 red validation suite must FAIL D2
    r = make_repo()
    cfg = json.loads((r / ".claude/qas-verify.json").read_text())
    cfg["validation"] = [{"name": "red", "cmd": ["python3", "-c", "raise SystemExit(1)"], "timeout": 30}]
    (r / ".claude/qas-verify.json").write_text(json.dumps(cfg))
    (r / "x.md").write_text("x\n")
    rc, rep = run_verify(r)
    case("M3-red-suite-fails", rc == 1 and rep["checks"]["D2-validation"]["verdict"] == "FAIL", f"rc={rc} (want 1)")

    # M4 risk file without record
    r = make_repo()
    (r / "auth_helper.py").write_text('"""doc."""\n')
    rc, rep = run_verify(r)
    case("M4-risk-no-record", rc == 1 and rep["checks"]["D3-security-gate"]["verdict"] == "FAIL",
         f"rc={rc} D3={rep['checks']['D3-security-gate']['verdict']}")

    # M5 risk file + fresh record NAMING it → D3 passes, D1 stays honest
    # NOTE the `evidence` field: this fixture carried none until 2026-08-04, and passed — which is
    # precisely round-5 finding H1. verify.py's private judge never looked at `checks` or
    # `evidence`; the shared judge it now calls always did. The fixture was WRONG, not the gate.
    r = make_repo()
    (r / "auth_helper.py").write_text('"""doc."""\n')
    rec = r / "docs/status/verification"
    rec.mkdir(parents=True)
    (rec / "ok.json").write_text(json.dumps(
        {"date": date.today().isoformat(), "diff": "auth_helper.py hardened", "checks": ["reviewed"],
         "evidence": "python3 -m pytest auth_helper_test.py — 4 passed"}))
    rc, rep = run_verify(r)
    case("M5-record-binds", rc == 2 and rep["checks"]["D3-security-gate"]["verdict"] == "PASS"
         and rep["checks"]["D1-acceptance-evidence"]["verdict"] == "NEEDS-OWNER",
         f"rc={rc} D3={rep['checks']['D3-security-gate']['verdict']}")

    # M6 stale record must NOT count
    r = make_repo()
    (r / "auth_helper.py").write_text('"""doc."""\n')
    rec = r / "docs/status/verification"
    rec.mkdir(parents=True)
    old = (date.today() - timedelta(days=30)).isoformat()
    (rec / "old.json").write_text(json.dumps({"date": old, "diff": "auth_helper.py", "checks": ["x"]}))
    rc, rep = run_verify(r)
    case("M6-stale-record-rejected", rc == 1, f"rc={rc} (want 1)")

    # M7 secret in added lines; value never echoed
    r = make_repo()
    secret = "sk_live_" + "a1b2c3d4e5f6g7h8"
    (r / "cfg.py").write_text(f'"""doc."""\nAPI_KEY = "{secret}"\n')
    rc, rep = run_verify(r)
    leaked = secret in json.dumps(rep)
    case("M7-secret-caught", rc == 1 and rep["checks"]["D4-no-secrets"]["verdict"] == "FAIL" and not leaked,
         f"rc={rc} leaked={leaked}")

    # M8 undocumented .py
    r = make_repo()
    (r / "tool.py").write_text("x = 1\n")
    rc, rep = run_verify(r)
    case("M8-undocumented-py", rc == 1 and rep["checks"]["D7-documented"]["verdict"] == "FAIL", f"rc={rc}")

    # M9 ⛔ marker in added lines
    r = make_repo()
    (r / "plan.md").write_text("## next\n⛔ STOP: unresolved — ask the owner\n")
    rc, rep = run_verify(r)
    case("M9-stop-marker", rep["checks"]["D9-no-stop-assumed"]["verdict"] == "NEEDS-OWNER",
         rep["checks"]["D9-no-stop-assumed"]["verdict"])

    # M10 missing config must fail LOUDLY
    r = make_repo()
    (r / ".claude/qas-verify.json").unlink()
    rc, _ = run_verify(r)
    case("M10-no-config-fails", rc == 1, f"rc={rc} (want 1, never silent green)")

    # M11 big change with no planning/status touch
    r = make_repo()
    for i in range(7):
        (r / f"f{i}.md").write_text("x\n")
    rc, rep = run_verify(r)
    case("M11-log-owed", rep["checks"]["D8-master-updated"]["verdict"] == "NEEDS-OWNER",
         rep["checks"]["D8-master-updated"]["verdict"])

    # M12 RECORD SELECTION. Found 2026-07-26 while the gate-defect fixes were being verified: the
    #     verifier took the newest record by DATE and broke ties by filename, then demanded that
    #     the one it happened to pick name the changed risk files. Two failures in one:
    #       * false FAIL — a record that binds is ignored because a same-date neighbour sorts later;
    #       * false PASS — the neighbour is accepted merely for mentioning one of the filenames,
    #         which is the rubber-stamp the commit gate's binding rule exists to refuse, one layer
    #         up. Yesterday's record naming the auth module would vouch for today's change to it.
    #     The verifier must SEARCH the fresh records for one that binds, not pick one and hope.
    r = make_repo()
    recs = r / "docs/status/verification"
    recs.mkdir(parents=True)
    today = date.today().isoformat()
    (recs / "aaa-binding.json").write_text(json.dumps({
        "date": today, "diff": "reworked auth.py", "checks": ["suite"], "evidence": "ran it"}))
    (recs / "zzz-unrelated.json").write_text(json.dumps({
        "date": today, "diff": "totally different work", "checks": ["x"], "evidence": "y"}))
    (r / "auth.py").write_text("# risk\n")
    rc, rep = run_verify(r)
    case("M12-binding-record-found-past-a-neighbour",
         rep["checks"]["D1-acceptance-evidence"]["verdict"] != "FAIL",
         rep["checks"]["D1-acceptance-evidence"]["evidence"])

    # M12b the same search must not turn into "any record mentioning the name is fine"
    r = make_repo()
    recs = r / "docs/status/verification"
    recs.mkdir(parents=True)
    (recs / "unrelated.json").write_text(json.dumps({
        "date": date.today().isoformat(), "diff": "unrelated work",
        "checks": ["x"], "evidence": "y"}))
    (r / "auth.py").write_text("# risk\n")
    rc, rep = run_verify(r)
    case("M12b-no-binding-record-still-fails",
         rep["checks"]["D1-acceptance-evidence"]["verdict"] == "FAIL",
         rep["checks"]["D1-acceptance-evidence"]["evidence"])

    # M12c COVERAGE. Two fresh records both bind, but one was written for this change and the other
    #      merely mentions one of the files in passing. Picking by sort order returned the passing
    #      mention on the first real run — legal under "names at least one", and still the wrong
    #      evidence. The fuller record must win.
    r = make_repo()
    recs = r / "docs/status/verification"
    recs.mkdir(parents=True)
    today = date.today().isoformat()
    (recs / "zzz-passing-mention.json").write_text(json.dumps({
        "date": today, "diff": "other work that also touched auth.py", "checks": ["x"],
        "evidence": "y"}))
    (recs / "aaa-this-change.json").write_text(json.dumps({
        "date": today, "diff": "reworked auth.py and credentials.py together",
        "checks": ["suite"], "evidence": "ran it"}))
    (r / "auth.py").write_text("# risk\n")
    (r / "credentials.py").write_text("# risk\n")
    rc, rep = run_verify(r)
    case("M12c-fullest-record-wins",
         "aaa-this-change.json" in rep["checks"]["D1-acceptance-evidence"]["evidence"],
         rep["checks"]["D1-acceptance-evidence"]["evidence"])

    # M12d THE FAILURE-CLASS SENTENCE IS NOT COVERAGE (independent review 2026-08-01, F-4).
    #      The commit gate gained a required, free-prose `failure_class` field and correctly
    #      excluded it from its own coverage test — but THIS verifier still scored coverage over
    #      the whole record, so a class sentence naming a risk file discharged the bind here while
    #      the gate refused it. The change closed the hole in one consumer of the record and opened
    #      it in the other; both now call verification_gate._coverage_blob. A record whose ONLY
    #      mention of auth.py sits inside the class sentence must NOT bind.
    r = make_repo()
    recs = r / "docs/status/verification"
    recs.mkdir(parents=True)
    (recs / "class-sentence-only.json").write_text(json.dumps({
        "date": date.today().isoformat(), "diff": "totally unrelated work",
        "checks": ["x"], "evidence": "y",
        "failure_class": {"new": "auth.py returned success while writing nothing"}}))
    (r / "auth.py").write_text("# risk\n")
    rc, rep = run_verify(r)
    case("M12d-class-sentence-does-not-discharge-coverage",
         rep["checks"]["D1-acceptance-evidence"]["verdict"] == "FAIL",
         rep["checks"]["D1-acceptance-evidence"]["evidence"])

    # M12e THE FAILURE-CLASS FIELD BINDS HERE TOO (independent review 2026-08-01, F4). The commit
    #      gate refuses a record with no failure_class; this verifier used not to look at the field
    #      at all, so /qas-gate could certify a change DONE on evidence the gate would reject
    #      minutes later. Two consumers, two definitions of a valid record — FC-011.
    #      NOTE the registry file: without it the project has NOT adopted the rule and the check
    #      correctly does not apply, which is why the other fixtures here are unaffected and why
    #      this case has to build the adopting shape explicitly.
    r = make_repo()
    (r / "docs/harness").mkdir(parents=True)
    (r / "docs/harness/failure-classes.json").write_text(json.dumps(
        {"entries": [{"id": "FC-001", "class": "a subsystem reports success producing nothing"}]}))
    # COMMIT THE ADOPTION MARKER, exactly as M12f below already does. It is pre-existing STATE,
    # not part of the change under test — and since 2026-08-05 (away-queue rank 26) this path is
    # itself a risk trigger, so leaving it uncommitted put a second risk file in the change set
    # that the record does not name, and M12e2 failed for a reason that has nothing to do with
    # failure_class. Each case controls exactly one variable; this restores that.
    sh(r, "git", "add", "-A")
    sh(r, "git", "commit", "-qm", "adopt the failure-class registry")
    recs = r / "docs/status/verification"
    recs.mkdir(parents=True)
    base = {"date": date.today().isoformat(), "diff": "reworked auth.py", "checks": ["suite"],
            "evidence": "ran it"}
    (recs / "no-class.json").write_text(json.dumps(base))
    (r / "auth.py").write_text("# risk\n")
    rc, rep = run_verify(r)
    case("M12e-record-without-failure-class-does-not-bind",
         rep["checks"]["D1-acceptance-evidence"]["verdict"] == "FAIL",
         rep["checks"]["D1-acceptance-evidence"]["evidence"])

    # ...and the same record binds once the field is supplied. Without this half the case above
    # would also pass if the field were rejected for the wrong reason, or always.
    (recs / "no-class.json").write_text(json.dumps({**base, "failure_class": "none"}))
    rc, rep = run_verify(r)
    case("M12e2-supplying-failure-class-makes-it-bind",
         rep["checks"]["D1-acceptance-evidence"]["verdict"] != "FAIL",
         rep["checks"]["D1-acceptance-evidence"]["evidence"])

    # M12f THE EXPECTATION BINDS HERE TOO (independent review 2026-08-02, F2/F3). The commit gate
    #      requires `expectation`; this verifier did not, so /qas-gate would certify DONE on a
    #      record the gate refuses minutes later — FC-011 re-opened in the same function that had
    #      just closed it for failure_class. NOTE the fixture must ADOPT the loop (scripts/learning/
    #      loop.py present), or the check cannot fire and the case is green for the wrong reason.
    r = make_repo()
    (r / "docs/harness").mkdir(parents=True)
    (r / "docs/harness/failure-classes.json").write_text(json.dumps(
        {"entries": [{"id": "FC-001", "class": "a subsystem reports success producing nothing"}]}))
    (r / "scripts/learning").mkdir(parents=True)
    (r / "scripts/learning/loop.py").write_text("# the loop\n")
    sh(r, "git", "add", "-A"); sh(r, "git", "commit", "-qm", "adopt the loop")
    recs = r / "docs/status/verification"; recs.mkdir(parents=True)
    base = {"date": date.today().isoformat(), "diff": "reworked auth.py", "checks": ["suite"],
            "evidence": "ran it", "failure_class": "none"}
    (recs / "no-exp.json").write_text(json.dumps(base))
    (r / "auth.py").write_text("# risk\n")
    rc, rep = run_verify(r)
    case("M12f-record-without-expectation-does-not-bind",
         rep["checks"]["D1-acceptance-evidence"]["verdict"] == "FAIL",
         rep["checks"]["D1-acceptance-evidence"]["evidence"])

    (recs / "no-exp.json").write_text(json.dumps(
        {**base, "expectation": "the loader stops trusting its own output once this lands"}))
    rc, rep = run_verify(r)
    case("M12f2-supplying-expectation-makes-it-bind",
         rep["checks"]["D1-acceptance-evidence"]["verdict"] != "FAIL",
         rep["checks"]["D1-acceptance-evidence"]["evidence"])

    # ---- H1: verify.py must not carry a private, weaker judge ---------------------------------
    # Round 5 (2026-08-03) built the CHEAPEST GREEN /qas-gate out of one record: dated in the
    # future (so the private freshness test `today - d <= max_age` went negative and it was fresh
    # forever), with empty `checks` and empty `evidence` (which that judge never looked at). The
    # commit gate refuses all three. Each of the four cases below reddens if verify.py stops
    # calling verification_gate._one_record_problems and re-grows its own opinion.

    def _h1_repo():
        """A repo with one changed risk file and an empty records dir, ready for one record."""
        rr = make_repo()
        (rr / "auth.py").write_text("# risk\n")
        (rr / "docs/status/verification").mkdir(parents=True)
        return rr, rr / "docs/status/verification"

    r, recs = _h1_repo()
    (recs / "future.json").write_text(json.dumps({
        "date": "2099-01-01", "diff": "reworked auth.py", "checks": ["suite"], "evidence": "ran it"}))
    rc, rep = run_verify(r)
    case("H1a-future-dated-record-does-NOT-bind",
         rep["checks"]["D1-acceptance-evidence"]["verdict"] == "FAIL",
         rep["checks"]["D1-acceptance-evidence"]["evidence"])

    r, recs = _h1_repo()
    (recs / "nochecks.json").write_text(json.dumps({
        "date": date.today().isoformat(), "diff": "reworked auth.py", "checks": [],
        "evidence": "ran it"}))
    rc, rep = run_verify(r)
    case("H1b-empty-checks-does-NOT-bind",
         rep["checks"]["D1-acceptance-evidence"]["verdict"] == "FAIL",
         rep["checks"]["D1-acceptance-evidence"]["evidence"])

    r, recs = _h1_repo()
    (recs / "noevidence.json").write_text(json.dumps({
        "date": date.today().isoformat(), "diff": "reworked auth.py", "checks": ["suite"],
        "evidence": "   "}))
    rc, rep = run_verify(r)
    case("H1c-empty-evidence-does-NOT-bind",
         rep["checks"]["D1-acceptance-evidence"]["verdict"] == "FAIL",
         rep["checks"]["D1-acceptance-evidence"]["evidence"])

    # H1d PARTIAL COVERAGE IS NO LONGER ENOUGH — the owner-ruled tightening, stated as a case so it
    #     cannot be quietly relaxed back. The old scorer accepted "names at least one changed risk
    #     file" and merely preferred the record naming the most; the commit gate has always
    #     demanded ALL of them. Two consumers, two thresholds, is the disjunction H1 describes.
    r = make_repo()
    recs = r / "docs/status/verification"
    recs.mkdir(parents=True)
    (recs / "half.json").write_text(json.dumps({
        "date": date.today().isoformat(), "diff": "reworked auth.py only", "checks": ["suite"],
        "evidence": "ran it"}))
    (r / "auth.py").write_text("# risk\n")
    (r / "credentials.py").write_text("# risk\n")
    rc, rep = run_verify(r)
    case("H1d-PARTIAL-coverage-does-NOT-bind",
         rep["checks"]["D1-acceptance-evidence"]["verdict"] == "FAIL",
         rep["checks"]["D1-acceptance-evidence"]["evidence"])

    # ...and naming BOTH makes the same change bind, so H1d is not green because everything fails.
    (recs / "half.json").write_text(json.dumps({
        "date": date.today().isoformat(), "diff": "reworked auth.py and credentials.py",
        "checks": ["suite"], "evidence": "ran it"}))
    rc, rep = run_verify(r)
    case("H1d2-naming-EVERY-risk-file-binds",
         rep["checks"]["D1-acceptance-evidence"]["verdict"] != "FAIL",
         rep["checks"]["D1-acceptance-evidence"]["evidence"])

    ok = sum(1 for _, o, _ in RESULTS if o)
    print(f"\n{ok}/{len(RESULTS)} mutation cases passed")
    return 0 if ok == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
