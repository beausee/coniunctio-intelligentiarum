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
