#!/usr/bin/env python3
"""
push_gate_test.py — prove the D30 boundary: what the commit hook structurally cannot catch,
the push hook must.

WHY THIS SUITE EXISTS (D30, 2026-07-27)
    Git runs `commit-msg` for `git commit` ONLY. Cherry-pick, revert, rebase and `git am` create
    commits without ever invoking it (a git fact, reported as B-1 by the template audit and
    re-confirmed here), and a commit that replaces the shim disarms it for that same commit
    (commit_gate_test 17b). The owner chose option B: state the limit accurately AND re-scan the
    outgoing range at pre-push. This suite is the proof for both halves:

      * the ESCAPE cases assert the ungated paths REALLY land at the commit boundary — the limit
        is demonstrated, not believed;
      * the CATCH cases assert the same commits are then refused at `git push` / at `git am`
        apply time — by real hooks in a real repo pushing to a real bare remote.

    Same oracle discipline as commit_gate_test: no mocks, assert on whether the remote's history
    grew / the commit landed, never on what a helper returned.
    The cases are grouped by fixture — one `_make_pair()` repo+bare-origin pair per group — and the
    groups RUN CONCURRENTLY in a thread pool (`GROUPS`, one `_g_*` function each, named after the
    fixture directory it builds), because nearly all of the wall time here is spent waiting on child
    git processes rather than on Python itself. A group is exactly the span of ONE fixture: a case
    that reuses an earlier fixture's `repo` stays in that earlier group, because the state it asserts
    on was built by the cases before it. Each group collects into its OWN results list (`_CURRENT`),
    and those lists are concatenated in GROUP-DEFINITION order before printing, so the report is
    byte-identical to a sequential run no matter which group finishes first.

RUN:  python3 scripts/harness-gates/push_gate_test.py     (exit 0 = all pass)
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import threading
from datetime import date, timedelta
from pathlib import Path

# Kill the trace stream for the whole suite (subprocesses inherit it): these cases run the
# REAL gate scripts against fixture repos, and fixture verdicts must never enter the real
# trace corpus (scripts/trace/trace.py AOL_TRACE kill-switch, ADR 0012). The suites passing
# with tracing wired is itself the proof the kill-switch bites on the new producer paths.
os.environ["AOL_TRACE"] = "0"

HERE = Path(__file__).resolve().parent
RESULTS: list[tuple[str, bool, str]] = []

#: The results list of the group running in THIS thread. The groups run concurrently, so appending
#: straight to RESULTS would order the report by completion; each group therefore fills its own
#: list and main() concatenates them in definition order. Unset (outside any group) means "append
#: to RESULTS", so a check() call made outside a group still lands somewhere visible.
_CURRENT = threading.local()


def _git(repo: Path, *args: str):
    return subprocess.run(["git", "-C", str(repo), *args], text=True, capture_output=True)


def _make_pair(tmp: Path) -> tuple[Path, Path]:
    """A working repo with the real hooks installed + a bare 'origin' it pushes to.

    secret-scan.sh is stubbed to `exit 0`: this suite tests the VERIFICATION re-scan, and each
    case must control exactly one variable. The secret scan has its own proof (SECURITY.md).
    """
    repo, origin = tmp / "work", tmp / "origin.git"
    origin.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@t.t")
    _git(repo, "config", "user.name", "t")
    (repo / "scripts" / "harness-gates").mkdir(parents=True)
    (repo / "scripts" / "git-hooks").mkdir(parents=True)
    for f in ("commit_gate.py", "verification_gate.py", "push_gate.py"):
        (repo / "scripts" / "harness-gates" / f).write_bytes((HERE / f).read_bytes())
    for h in ("commit-msg", "pre-push", "pre-applypatch"):
        hook = repo / "scripts" / "git-hooks" / h
        hook.write_bytes((HERE.parent / "git-hooks" / h).read_bytes())
        hook.chmod(0o755)
    scan = repo / "scripts" / "secret-scan.sh"
    scan.write_text("#!/bin/sh\nexit 0\n")
    scan.chmod(0o755)
    (repo / ".claude").mkdir()
    (repo / ".claude" / "harness-gates.json").write_text(json.dumps({
        "enabled": True,
        "verification_dir": "docs/status/verification",
        "override_tag_regex": r"\[gate-ok:[^\]]+\]",
        "fail_closed": True,
        "risk_patterns": [r"(^|/)\.env$", r"(^|/)auth\.py$", r"(^|/)scripts/git-hooks/"],
    }))
    _git(repo, "config", "core.hooksPath", "scripts/git-hooks")
    (repo / ".gitignore").write_text("docs/status/verification-gate.log\n__pycache__/\n")
    (repo / "README.md").write_text("hello\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init [gate-ok: bootstrap]")
    _git(repo, "remote", "add", "origin", str(origin))
    r = _git(repo, "push", "-q", "-u", "origin", "main")
    assert r.returncode == 0, f"bootstrap push failed: {r.stderr}"
    return repo, origin


def _record(repo: Path, name: str, body: dict) -> None:
    d = repo / "docs" / "status" / "verification"
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(json.dumps(body))


def _commit_at(repo: Path, day: str, msg: str) -> None:
    """Commit with hooks OFF, stamped on a chosen day — 'history made elsewhere', on a chosen date.

    Hooks are off because these cases exercise the PUSH re-scan; the commit-msg gate has its own
    suite. The date is settable because a repair-path case is only meaningful when the vouching
    record and the commit it vouches for fall on DIFFERENT days (see C8).
    """
    stamp = f"{day}T12:00:00"
    subprocess.run(["git", "-C", str(repo), "-c", "core.hooksPath=/dev/null",
                    "commit", "-q", "-m", msg],
                   env={**os.environ, "GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp},
                   check=True)


def _good_record(names: str = ".env") -> dict:
    return {"diff": f"touches {names}", "checks": ["ran the suite"],
            "evidence": "push_gate_test.py", "date": date.today().isoformat()}


def check(name: str, ok: bool, detail: str = "") -> None:
    bucket = getattr(_CURRENT, "results", None)
    if bucket is None:
        bucket = RESULTS
    bucket.append((name, bool(ok), "" if ok else detail))


def _push_ok(repo: Path) -> tuple[bool, str]:
    r = _git(repo, "push", "origin", "main")
    return r.returncode == 0, (r.stderr or r.stdout)[-400:]


def _mk_patch(tmp: Path, risk: bool, tag: str = "", name: str = "") -> Path:
    """An mbox patch produced by a FOREIGN repo with no hooks — the emailed-patch scenario."""
    donor = tmp / ("donor-" + (name or ("risk" if risk else "clean")))
    donor.mkdir()
    _git(donor, "init", "-q")
    _git(donor, "config", "user.email", "o@o.o")
    _git(donor, "config", "user.name", "outsider")
    (donor / "seed.txt").write_text("s\n")
    _git(donor, "add", "-A")
    _git(donor, "commit", "-q", "-m", "seed")
    (donor / ("auth.py" if risk else "notes.txt")).write_text("payload = 1\n")
    _git(donor, "add", "-A")
    msg = ("add file " + tag).strip()
    _git(donor, "commit", "-q", "-m", msg)
    out = _git(donor, "format-patch", "-1", "-o", str(tmp / "patches"))
    return Path(out.stdout.strip().splitlines()[-1])


def _g_cherry(tmp: Path) -> None:
    # ---------------- THE ESCAPES: demonstrate the git fact, don't believe it -------------
    # E1 cherry-pick of a risk commit lands with NO commit-msg gate. The donor branch commits
    #    it WITH an override so it can exist at all; the cherry-pick keeps the message, so we
    #    strip the tag via -e? No — cherry-pick -n + commit --no-verify would be cheating.
    #    Instead the donor branch is created with the hook DISABLED (simulating "made
    #    elsewhere"), which is exactly the B-1 scenario: history you did not gate.
    repo, origin = _make_pair(tmp / "cherry")
    _git(repo, "checkout", "-q", "-b", "side")
    _git(repo, "config", "core.hooksPath", "/dev/null")     # foreign, ungated history
    (repo / ".env").write_text("SECRET=x\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "risk made elsewhere")
    side_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _git(repo, "config", "core.hooksPath", "scripts/git-hooks")  # hooks back ON
    _git(repo, "checkout", "-q", "main")
    before = _git(repo, "rev-list", "--count", "HEAD").stdout.strip()
    _git(repo, "cherry-pick", side_sha)
    after = _git(repo, "rev-list", "--count", "HEAD").stdout.strip()
    check("E1 ESCAPE: cherry-pick of an ungated risk commit LANDS (git fact, commit-msg never ran)",
          after != before, "cherry-pick did not land — the premise of D30 needs re-checking")
    ok, why = _push_ok(repo)
    check("C1 CATCH: ...and pre-push REFUSES that range", not ok, f"push succeeded: {why}")

    # C1b the same push goes through once a record vouching for the commit is added on top
    _record(repo, "r.json", _good_record())
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "add record [gate-ok: record for cherry-picked risk]")
    ok, why = _push_ok(repo)
    check("C1b RESOLVE: adding a bound record on top lets the SAME range push", ok, why)


def _g_failureclass(tmp: Path) -> None:
    """The failure_class field must survive the paths that skip commit-msg (review 2026-08-01, F1).

    THE DEFECT THIS PINS. push_gate called _one_record_problems WITHOUT a registry view, so
    _failure_class_problems returned "no problems" unconditionally and the field was unenforced on
    cherry-pick / revert / rebase / git am — precisely the paths this gate exists to backstop.
    Composed with the pre-existing `--amend` blind spot it was a complete, silent bypass needing no
    override and no --no-verify: commit legitimately, then amend the field out and push.

    AND THE OPPOSITE ERROR, which is why C20c exists. Enforcing on EVERY outgoing commit would
    retro-fail history authored before the rule existed — measured at the time: one unpushed commit
    whose author could not have satisfied a field that did not yet exist. The boundary is the
    commit's own parent tree (push_gate._classes_at): if that tree's copy of the gate could not
    enforce the rule, the commit is exempt because it genuinely was. A test that only proved the
    blocking half would have shipped a gate that refuses every legacy push.
    """
    fc_rel = "docs/harness/failure-classes.json"
    seed = {"entries": [{"id": "FC-001", "class": "a subsystem reports success producing nothing"}]}

    # ---- C20a the bypass is closed: an ungated risk commit + a record with NO failure_class.
    repo, origin = _make_pair(tmp / "fcpush")
    (repo / "docs" / "harness").mkdir(parents=True, exist_ok=True)
    (repo / fc_rel).write_text(json.dumps(seed))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "adopt the failure-class registry [gate-ok: bootstrap]")

    _git(repo, "checkout", "-q", "-b", "side")
    _git(repo, "config", "core.hooksPath", "/dev/null")      # foreign, ungated history
    (repo / ".env").write_text("SECRET=x\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "risk made elsewhere")
    side_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _git(repo, "config", "core.hooksPath", "scripts/git-hooks")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "cherry-pick", side_sha)

    _record(repo, "r.json", _good_record())                  # NO failure_class
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "add record [gate-ok: record for cherry-picked risk]")
    ok, why = _push_ok(repo)
    check("C20a CATCH: a record with NO failure_class does not vouch at push either",
          not ok, f"push succeeded — the field is unenforced on gate-skipping paths: {why}")

    # ---- C20b and the same range pushes once the field is supplied.
    rec = _good_record(); rec["failure_class"] = "none"
    _record(repo, "r.json", rec)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "supply the class [gate-ok: record repair]")
    ok, why = _push_ok(repo)
    check("C20b RESOLVE: supplying failure_class lets the SAME range push", ok, why)

    # ---- C20c history authored BEFORE the rule landed stays exempt, and C20d proves the boundary
    #      cannot be inherited — the defect the first version shipped. A commit dated before
    #      FC_ADOPTION is exempt; one dated after is bound, on the SAME branch, in the SAME push.
    from push_gate import FC_ADOPTION
    before = (FC_ADOPTION - timedelta(days=2)).isoformat()
    after = (FC_ADOPTION + timedelta(days=1)).isoformat()

    repo2, _ = _make_pair(tmp / "fcpush-legacy")
    (repo2 / "docs" / "harness").mkdir(parents=True, exist_ok=True)
    (repo2 / fc_rel).write_text(json.dumps(seed))
    _git(repo2, "add", "-A")
    _git(repo2, "commit", "-q", "-m", "adopt the registry [gate-ok: bootstrap]")
    _git(repo2, "config", "core.hooksPath", "/dev/null")
    (repo2 / ".env").write_text("SECRET=x\n")
    _record(repo2, "r.json", _good_record())                 # NO failure_class
    _git(repo2, "add", "-A")
    _commit_at(repo2, before, "risk commit authored before the rule existed")
    _git(repo2, "config", "core.hooksPath", "scripts/git-hooks")
    ok, why = _push_ok(repo2)
    check("C20c EXEMPT: a commit authored before FC_ADOPTION still pushes", ok, why)

    # C20d THE INHERITANCE DEFECT. Same repo, same branch, a LATER commit — under the old
    # parent-tree predicate this inherited its parent's exemption and pushed. A date cannot be
    # inherited, so it must now be refused.
    _git(repo2, "config", "core.hooksPath", "/dev/null")
    (repo2 / "auth.py").write_text("# risk\n")
    _record(repo2, "r2.json", _good_record("auth.py"))       # still NO failure_class
    _git(repo2, "add", "-A")
    _commit_at(repo2, after, "risk commit authored AFTER the rule landed")
    _git(repo2, "config", "core.hooksPath", "scripts/git-hooks")
    ok, why = _push_ok(repo2)
    check("C20d CATCH: a later commit on the SAME branch does NOT inherit the exemption",
          not ok, f"push succeeded — the boundary is inheritable again: {why}")


def _g_expectation(tmp: Path) -> None:
    """The `expectation` requirement at the PUSH boundary (independent review 2026-08-02, F3).

    This half shipped with ZERO tests: deleting `adopted = _learning_adopted(...)` from
    push_gate.evaluate_range left all 23 suites green. And the push gate is the ONLY net for
    --amend, cherry-pick, revert and rebase — so the untested line was the one guarding the paths
    the commit gate structurally cannot see. Same defect as `commit_gate_test._g_expectation`, whose
    docstring diagnosed it correctly and was then not applied to its twin. Fixtures must ADOPT the
    loop or nothing here can fire.
    """
    repo, origin = _make_pair(tmp / "exppush")
    (repo / "scripts" / "learning").mkdir(parents=True, exist_ok=True)
    (repo / "scripts" / "learning" / "loop.py").write_text("# the loop\n")
    (repo / "docs" / "harness").mkdir(parents=True, exist_ok=True)
    (repo / "docs" / "harness" / "failure-classes.json").write_text(
        json.dumps({"entries": [{"id": "FC-001", "class": "reports success producing nothing"}]}))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "adopt the loop [gate-ok: bootstrap]")

    _git(repo, "checkout", "-q", "-b", "side")
    _git(repo, "config", "core.hooksPath", "/dev/null")
    (repo / ".env").write_text("SECRET=x\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "risk made elsewhere")
    side = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _git(repo, "config", "core.hooksPath", "scripts/git-hooks")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "cherry-pick", side)

    rec = _good_record(); rec["failure_class"] = "none"          # valid EXCEPT the expectation
    _record(repo, "r.json", rec)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "add record [gate-ok: record for cherry-picked risk]")
    ok, why = _push_ok(repo)
    check("C21a CATCH: a record with NO expectation does not vouch at push either",
          not ok, f"push succeeded — the field is unenforced on gate-skipping paths: {why}")

    rec["expectation"] = "the cherry-picked change stops bypassing the record requirement"
    _record(repo, "r.json", rec)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "supply the expectation [gate-ok: record repair]")
    ok, why = _push_ok(repo)
    check("C21b RESOLVE: supplying it lets the SAME range push", ok, why)


def _g_detector(tmp: Path) -> None:
    """D10's real-input denominator at the PUSH boundary (independent review 2026-08-03, H2).

    THE DEFECT THIS PINS, and it is the fourth instance of one shape. push_gate's per-commit loop
    called `_risk_matches` / `_risk_files` directly and never learned that `detector_paths` exists,
    so `_one_record_problems` was handed nothing for `detector_hits` — a parameter whose default
    meant "skip the check". Two consequences, both reproduced by the reviewer with a genuine
    cherry-pick and no `--no-verify`:
      * a commit touching ONLY a declared detector path (which in this repo matches no risk
        pattern) had no trigger at all at push, so it went through with no record whatsoever;
      * a record omitting `real_input` was refused at commit and accepted at push.

    Round 4 had found the IDENTICAL omission in this same loop for `classes` and fixed it by adding
    one argument. One round later the slot next to it was still empty. The fix is therefore
    structural: both boundaries now call verification_gate.resolve_risk, and `detector_hits` is a
    required keyword argument that raises rather than defaulting to "skip".

    D22c is the half that stops this passing for the wrong reason: the same range must PUSH once
    `real_input` is supplied, or a gate that simply refused everything would look identical.
    """
    repo, origin = _make_pair(tmp / "detpush")
    # Declare a detector path AND a floor. `scanner.sh` deliberately matches NO risk pattern in
    # this fixture's list — that is the case the commit gate documents and the push gate missed.
    cfg = json.loads((repo / ".claude" / "harness-gates.json").read_text())
    cfg["detector_paths"] = ["tools/scanner.sh"]
    cfg["detector_floor"] = 2
    (repo / ".claude" / "harness-gates.json").write_text(json.dumps(cfg))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "declare a detector [gate-ok: bootstrap]")

    # An ungated commit touching ONLY the detector, with NO record at all.
    _git(repo, "checkout", "-q", "-b", "side")
    _git(repo, "config", "core.hooksPath", "/dev/null")
    (repo / "tools").mkdir(parents=True, exist_ok=True)
    (repo / "tools" / "scanner.sh").write_text("#!/bin/sh\n# judges natural input\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "detector change made elsewhere")
    side = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _git(repo, "config", "core.hooksPath", "scripts/git-hooks")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "cherry-pick", side)
    ok, why = _push_ok(repo)
    check("D22a CATCH: a detector-only commit with NO record is REFUSED at push",
          not ok, f"push succeeded — push_gate does not know detector_paths exists: {why}")

    # A record that binds in every other way but carries no real_input must STILL not vouch.
    rec = _good_record("tools/scanner.sh")
    rec["failure_class"] = "none"
    _record(repo, "r.json", rec)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "add record [gate-ok: record for the detector change]")
    ok, why = _push_ok(repo)
    check("D22b CATCH: a record with NO real_input does not vouch for a detector change at push",
          not ok, f"push succeeded — the denominator is unenforced at the push boundary: {why}")

    # ...and the floor is the project's, not a hardcoded 1: a denominator BELOW it still refuses.
    rec["real_input"] = {"command": "./tools/scanner.sh corpus/", "denominator": 1,
                         "source": "credentials published in third-party breach write-ups"}
    _record(repo, "r.json", rec)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "denominator below the floor [gate-ok: record repair]")
    ok, why = _push_ok(repo)
    check("D22c CATCH: a denominator BELOW the project's floor does not vouch either",
          not ok, f"push succeeded — the floor is not being read at the push boundary: {why}")

    # THE OTHER HALF: at or above the floor, the same range pushes. Without this the three cases
    # above would pass just as happily against a gate that refuses everything.
    rec["real_input"]["denominator"] = 2
    _record(repo, "r.json", rec)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "denominator at the floor [gate-ok: record repair]")
    ok, why = _push_ok(repo)
    check("D22d RESOLVE: a real_input at the floor lets the SAME range push", ok, why)


def _g_rebase(tmp: Path) -> None:
    # E2/C2 REBASE re-creates commits without commit-msg. Make a gated override commit, then
    #       rebase it onto an amended base — the rebased copy is a NEW commit the hook never
    #       saw, but it KEEPS the [gate-ok:] message, so the re-scan must honour it (a rebase
    #       of properly-gated history must NOT block: that is the accepted-cost boundary).
    repo, origin = _make_pair(tmp / "rebase")
    (repo / ".env").write_text("SECRET=x\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "env [gate-ok: verified live]")
    _git(repo, "checkout", "-q", "-b", "tmpb", "HEAD~1")
    (repo / "base2.txt").write_text("b\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "new base")
    _git(repo, "checkout", "-q", "main")
    r = _git(repo, "rebase", "-q", "tmpb")
    check("E2 ESCAPE: rebase re-created the risk commit without the hook", r.returncode == 0,
          r.stderr[-200:])
    ok, why = _push_ok(repo)
    check("C2 HONOUR: a rebase of PROPERLY-GATED history still pushes (tags travel with messages)",
          ok, why)


def _g_shimkill(tmp: Path) -> None:
    # E3/C3 the shim-sabotage case (commit_gate_test 17b): the commit that replaces the shim
    #       with `exit 0` lands ungated — and must then be refused at push.
    repo, origin = _make_pair(tmp / "shimkill")
    (repo / "scripts" / "git-hooks" / "commit-msg").write_text("#!/bin/sh\nexit 0\n")
    _git(repo, "add", "-A")
    before = _git(repo, "rev-list", "--count", "HEAD").stdout.strip()
    _git(repo, "commit", "-q", "-m", "sabotage shim")
    after = _git(repo, "rev-list", "--count", "HEAD").stdout.strip()
    check("E3 ESCAPE: replacing the shim with exit 0 lands (worktree hook, 17b)", after != before)
    ok, why = _push_ok(repo)
    check("C3 CATCH: ...and pre-push REFUSES the sabotage commit", not ok, f"push succeeded: {why}")


def _g_clean(tmp: Path) -> None:
    # C4 a clean range and legacy gated history push untouched (false-positive guard). The
    #    bootstrap commit is override-tagged and already pushed; add ordinary work on top.
    repo, origin = _make_pair(tmp / "clean")
    (repo / "notes.txt").write_text("docs\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "docs")
    ok, why = _push_ok(repo)
    check("C4 CLEAN: an ordinary range pushes with no friction", ok, why)


def _g_staleness(tmp: Path) -> None:
    # C5 a record that was FRESH AT COMMIT TIME must not go stale by push time: freshness is
    #    measured against each commit's own date (the asof parameter), not against today.
    repo, origin = _make_pair(tmp / "staleness")
    (repo / ".env").write_text("SECRET=x\n")
    rec = _good_record()
    rec["date"] = "2026-07-01"
    _record(repo, "r.json", rec)
    _git(repo, "add", "-A")
    env = {"GIT_AUTHOR_DATE": "2026-07-01T12:00:00", "GIT_COMMITTER_DATE": "2026-07-01T12:00:00"}
    subprocess.run(["git", "-C", str(repo), "-c", "core.hooksPath=/dev/null",
                    "commit", "-q", "-m", "old gated work"],
                   env={**dict(__import__('os').environ), **env}, check=True)
    ok, why = _push_ok(repo)
    check("C5 ASOF: a record fresh at COMMIT time is honoured at push weeks later", ok, why)


def _g_am(tmp: Path) -> None:
    # E4/C6 `git am` — the emailed third-party patch, the highest-risk ungated path.
    repo, origin = _make_pair(tmp / "am")
    patch = _mk_patch(tmp / "am", risk=True)
    before = _git(repo, "rev-list", "--count", "HEAD").stdout.strip()
    r = _git(repo, "am", str(patch))
    after = _git(repo, "rev-list", "--count", "HEAD").stdout.strip()
    check("C6 CATCH: `git am` of a risk patch is refused AT APPLY TIME (pre-applypatch)",
          r.returncode != 0 and after == before,
          f"rc={r.returncode}, landed={after != before}: {(r.stderr or r.stdout)[-200:]}")
    _git(repo, "am", "--abort")

    # C6b a clean patch applies with no friction
    patch = _mk_patch(tmp / "am", risk=False)
    r = _git(repo, "am", str(patch))
    check("C6b CLEAN: a harmless patch applies via `git am` untouched", r.returncode == 0,
          (r.stderr or r.stdout)[-200:])

    # C6c an override-tagged risk patch is honoured (the escape hatch works on this path too)
    patch = _mk_patch(tmp / "am", risk=True, tag="[gate-ok: reviewed with the owner]", name="tagged")
    r = _git(repo, "am", str(patch))
    check("C6c OVERRIDE: a [gate-ok:] risk patch applies via `git am`", r.returncode == 0,
          (r.stderr or r.stdout)[-200:])


def _g_unconfigured(tmp: Path) -> None:
    # C7 a repo with NO gate config pushes untouched (global-safety acceptance, ADR 0010)
    repo, origin = _make_pair(tmp / "unconfigured")
    _git(repo, "rm", "-q", "--cached", ".claude/harness-gates.json")
    subprocess.run(["git", "-C", str(repo), "-c", "core.hooksPath=/dev/null",
                    "commit", "-q", "-m", "drop config"], check=True)
    (repo / ".claude" / "harness-gates.json").unlink()
    (repo / ".env").write_text("SECRET=x\n")
    _git(repo, "add", ".env")
    subprocess.run(["git", "-C", str(repo), "-c", "core.hooksPath=/dev/null",
                    "commit", "-q", "-m", "risk with no gate opted in"], check=True)
    ok, why = _push_ok(repo)
    check("C7 INERT: a repo that never opted in pushes untouched (no prompt, no error)", ok, why)


def _g_repairpath(tmp: Path) -> None:
    # -------- THE REPAIR PATH: the way OUT of a refusal must actually be walkable ----------
    # C8 push_gate's refusal tells you to "add a verification record for them in a NEW commit
    #    on top (no history rewrite needed)". Such a record is NECESSARILY dated LATER than the
    #    commit it vouches for, so the advice is only true if future-dating is judged against
    #    TODAY rather than against the commit's own date (`asof`). It was judged against `asof`,
    #    making the documented exit impossible and leaving history rewrite as the only way out —
    #    exactly what that path exists to avoid. Hit for real by a downstream project 2026-07-28.
    #    ⚠️ THE BACKDATE IS THE ENTIRE TEST. With the risk commit and the record both dated
    #    today, age == 0 and the BROKEN logic passes too — which is precisely why the
    #    pre-existing C1b sat here green while the bug was live. Five days apart is what makes
    #    the two implementations disagree.
    repo, origin = _make_pair(tmp / "repairpath")
    (repo / ".env").write_text("SECRET=x\n")
    _git(repo, "add", "-A")
    _commit_at(repo, (date.today() - timedelta(days=5)).isoformat(), "risk made elsewhere")
    ok, why = _push_ok(repo)
    check("C8a REFUSE: an ungated risk commit with no record is refused at push",
          not ok, f"push succeeded: {why}")

    _record(repo, "r.json", _good_record())        # dated TODAY — five days after that commit
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "add record [gate-ok: record for the older risk commit]")
    ok, why = _push_ok(repo)
    check("C8b REPAIR: a record added ON TOP vouches for a 5-day-OLDER commit (no rewrite)",
          ok, why)


def _g_recordpath(tmp: Path) -> None:
    # C10 WHAT COUNTS AS A RECORD PATH, at the push boundary (round 6, m0163).
    #     `_range_records` calls the shared verification_gate.is_record_path; this proves it is
    #     CALLED. Round 6 dropped this site's `continue` to `pass` and both mapped suites stayed
    #     green, so any committed JSON in an outgoing commit became a record candidate — an
    #     ungated range could vouch for itself with a file it was pushing anyway.
    #     Each case commits a PERFECTLY BOUND record body, so the PATH is the only variable.
    repo, origin = _make_pair(tmp / "recpath-out")
    (repo / ".env").write_text("SECRET=x\n")
    (repo / "package.json").write_text(json.dumps(_good_record()))
    _git(repo, "add", "-A")
    _commit_at(repo, date.today().isoformat(), "risk + a record at the wrong path")
    ok, why = _push_ok(repo)
    check("C10a a bound record committed OUTSIDE the verification dir does not vouch for the range",
          not ok, f"push succeeded: {why}")

    repo2, _ = _make_pair(tmp / "recpath-ext")
    (repo2 / ".env").write_text("SECRET=x\n")
    d = repo2 / "docs" / "status" / "verification"
    d.mkdir(parents=True, exist_ok=True)
    (d / "record.txt").write_text(json.dumps(_good_record()))
    _git(repo2, "add", "-A")
    _commit_at(repo2, date.today().isoformat(), "risk + a record with the wrong extension")
    ok, why = _push_ok(repo2)
    check("C10b a bound record committed INSIDE the dir but not .json does not vouch either",
          not ok, f"push succeeded: {why}")

    # The control: the SAME bytes at a real record path push clean. Without it, the two refusal
    # cases above would still pass with the gate replaced by an unconditional refusal.
    repo3, _ = _make_pair(tmp / "recpath-ok")
    (repo3 / ".env").write_text("SECRET=x\n")
    _record(repo3, "r.json", _good_record())
    _git(repo3, "add", "-A")
    _commit_at(repo3, date.today().isoformat(), "risk + a record at a real record path")
    ok, why = _push_ok(repo3)
    check("C10c ...and the SAME bytes under docs/status/verification/*.json DO vouch", ok, why)


def _g_futuredate(tmp: Path) -> None:
    # C9 ...and the anti-fraud half must survive that fix: a record claiming a day that has not
    #    happened yet is still refused, whatever the vouched commit's own date is.
    repo, origin = _make_pair(tmp / "futuredate")
    (repo / ".env").write_text("SECRET=x\n")
    rec = _good_record()
    rec["date"] = (date.today() + timedelta(days=1)).isoformat()
    _record(repo, "r.json", rec)
    _git(repo, "add", "-A")
    _commit_at(repo, date.today().isoformat(), "risk vouched by a tomorrow-dated record")
    ok, why = _push_ok(repo)
    check("C9 FRAUD: a record dated in the future is still refused", not ok,
          f"push succeeded: {why}")


def _g_newbranch_exclusion(tmp: Path) -> None:
    """The 2026-08-07 false positive: pushing a NEW branch computed its range against a STALE
    tracking ref and flagged already-pushed history as unvouched. The fix excludes everything
    the TARGET remote's freshly fetched refs already reach (`--not-refs=<prefix>` marker).
    Both halves asserted: the exclusion form returns ONLY the truly new commit, and the old
    single-sha form over the same repo still returns the ancient commits — proving the case
    can fail and that the marker is what fixes it."""
    import sys as _sys
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
    import push_gate

    repo = tmp / "newbranch-excl"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@t.t")
    _git(repo, "config", "user.name", "t")
    # Two OLD commits, one touching a risk-shaped path with no record — history the remote
    # already holds (its ref will point at old2's tip).
    (repo / "auth.py").write_text("a = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "old1 risky, unvouched")
    (repo / "auth.py").write_text("a = 2\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "old2 risky, unvouched")
    remote_tip = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _git(repo, "update-ref", "refs/remotes/__pushtarget__/main", remote_tip)
    # One genuinely NEW commit on a new branch.
    _git(repo, "checkout", "-q", "-b", "feature")
    (repo / "notes.txt").write_text("n\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "new clean commit")
    new_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    root_sha = _git(repo, "rev-list", "--max-parents=0", "HEAD").stdout.strip()

    excl = push_gate._outgoing(repo, "--not-refs=refs/remotes/__pushtarget__/", "HEAD")
    check("NEW-BRANCH exclusion form outgoing = only the truly new commit",
          excl == [new_sha], f"got {excl}")
    old_form = push_gate._outgoing(repo, root_sha, "HEAD")
    check("MUTATION the old single-sha form still drags in already-pushed history "
          "(the 2026-08-07 false positive is reproducible)",
          len(old_form) == 2 and new_sha in old_form)


GROUPS = (
    _g_newbranch_exclusion,
    _g_cherry,
    _g_failureclass,
    _g_expectation,
    _g_detector,
    _g_rebase,
    _g_shimkill,
    _g_clean,
    _g_staleness,
    _g_am,
    _g_unconfigured,
    _g_repairpath,
    _g_recordpath,
    _g_futuredate,
)


def main() -> int:
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        # One results list PER GROUP, filled by that group's own thread (see _CURRENT), so the
        # report can be rebuilt in DEFINITION order rather than in completion order.
        buckets: list[list[tuple[str, bool, str]]] = [[] for _ in GROUPS]

        def _run(idx: int) -> None:
            _CURRENT.results = buckets[idx]
            try:
                GROUPS[idx](tmp)
            except Exception as exc:                      # noqa: BLE001 — see below
                # A group that dies must COST a case, never quietly remove one: silently losing
                # rows would shrink the total and read as "fewer tests", which is the failure
                # mode this whole suite exists to make impossible.
                check(f"{GROUPS[idx].__name__} — GROUP CRASHED", False, repr(exc))
            finally:
                _CURRENT.results = None

        # Subprocess-bound work (git children), so threads are the right pool and the worker
        # count is about how many child processes to keep in flight, not about the GIL.
        workers = min(16, (os.cpu_count() or 4))
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(_run, range(len(GROUPS))))

        for bucket in buckets:
            RESULTS.extend(bucket)

    print("push gate — real pushes to a real bare remote, real `git am`")
    print("-" * 66)
    passed = 0
    for name, ok, detail in RESULTS:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        if detail:
            print(f"        {detail}")
        passed += ok
    print("-" * 66)
    print(f"  {passed}/{len(RESULTS)} passed")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
