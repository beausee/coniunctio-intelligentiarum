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

RUN:  python3 scripts/harness-gates/push_gate_test.py     (exit 0 = all pass)
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

# Kill the trace stream for the whole suite (subprocesses inherit it): these cases run the
# REAL gate scripts against fixture repos, and fixture verdicts must never enter the real
# trace corpus (scripts/trace/trace.py AOL_TRACE kill-switch, ADR 0012). The suites passing
# with tracing wired is itself the proof the kill-switch bites on the new producer paths.
os.environ["AOL_TRACE"] = "0"

HERE = Path(__file__).resolve().parent
RESULTS: list[tuple[str, bool, str]] = []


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
    RESULTS.append((name, bool(ok), "" if ok else detail))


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


def main() -> int:
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)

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

        # C4 a clean range and legacy gated history push untouched (false-positive guard). The
        #    bootstrap commit is override-tagged and already pushed; add ordinary work on top.
        repo, origin = _make_pair(tmp / "clean")
        (repo / "notes.txt").write_text("docs\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "docs")
        ok, why = _push_ok(repo)
        check("C4 CLEAN: an ordinary range pushes with no friction", ok, why)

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
