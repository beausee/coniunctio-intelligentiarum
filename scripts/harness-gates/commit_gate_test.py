#!/usr/bin/env python3
"""
commit_gate_test.py — prove the commit-msg gate against REAL git commits.

WHY THIS SHAPE
    The old gate's suites stayed green through four rounds while ~10 live bypasses existed, because
    they encoded the DESIGN's assumptions instead of the shell's behaviour (found in real use). So nothing here is mocked: each case builds a throwaway
    repository, installs the real hook via core.hooksPath, runs a real `git commit`, and asserts on
    whether the commit LANDED. Not on what a helper returned — on the repository's actual history.

    That is also why the "forms that used to need parsing" block matters most. Those cases (`-a`,
    pathspec, amend, aliases) are precisely where the previous design leaked. They pass here not
    because they are handled but because the gate never sees a command string at all.

THE ADOPTION RULE (2026-07-25): our findings must still hold after taking anything from another
    project. These cases encode OUR results — anti-rubber-stamp binding, freshness, the override,
    the index/worktree inversion — so any future port has to satisfy them or be changed.

RUN:  python3 scripts/harness-gates/commit_gate_test.py     (exit 0 = all pass)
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


def _make_repo(tmp: Path, enabled: bool = True) -> Path:
    """A real repo with the real hook installed the real way (core.hooksPath)."""
    repo = tmp
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@t.t")
    _git(repo, "config", "user.name", "t")
    (repo / "scripts" / "harness-gates").mkdir(parents=True, exist_ok=True)
    (repo / "scripts" / "git-hooks").mkdir(parents=True, exist_ok=True)
    for f in ("commit_gate.py", "verification_gate.py"):
        (repo / "scripts" / "harness-gates" / f).write_bytes((HERE / f).read_bytes())
    hook = repo / "scripts" / "git-hooks" / "commit-msg"
    hook.write_bytes((HERE.parent / "git-hooks" / "commit-msg").read_bytes())
    hook.chmod(0o755)
    (repo / ".claude").mkdir(exist_ok=True)
    (repo / ".claude" / "harness-gates.json").write_text(json.dumps({
        "enabled": enabled,
        "verification_dir": "docs/status/verification",
        "override_tag_regex": r"\[gate-ok:[^\]]+\]",
        "fail_closed": True,
        "risk_patterns": [r"(^|/)\.env$", r"(^|/)auth\.py$", r"(^|/)\.claude/settings\.json$"],
    }))
    _git(repo, "config", "core.hooksPath", "scripts/git-hooks")
    # The gate appends to its log on EVERY commit. Tracking that file means every branch switch
    # trips "local changes would be overwritten" — which is exactly what happened on the first real
    # template merge. An append-only operational log belongs in .gitignore, not in history.
    (repo / ".gitignore").write_text("docs/status/verification-gate.log\n__pycache__/\n")
    (repo / "README.md").write_text("hello\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init [gate-ok: bootstrap]")
    return repo


def _commit_config(repo: Path) -> None:
    """Commit a fixture's edited gate config, since the gate reads config from the committed tree.

    The override tag keeps this fixture commit itself from being gated — it touches `.claude/`,
    which is a risk trigger by design.
    """
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "test fixture: gate config [gate-ok: fixture]")


def _record(repo: Path, name: str, body: dict) -> None:
    d = repo / "docs" / "status" / "verification"
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(json.dumps(body))


def _good_record(names: str = ".env") -> dict:
    return {"diff": f"touches {names}", "checks": ["ran the suite"],
            "evidence": "commit_gate_test.py", "date": date.today().isoformat()}


def _assert(name: str, ok: bool, detail: str = "") -> None:
    """Assert on an observable OTHER than history growth (log contents, stderr, watchdog output).

    The mutation cases need this: "did the commit land" cannot distinguish a gate that passed from
    one that errored and stayed quiet — which was the defect (found by audit).
    """
    RESULTS.append((name, ok, "" if ok else detail))


def check(name: str, repo: Path, args: list[str], should_land: bool) -> None:
    """Run a real commit and assert on whether history grew — the only honest oracle here."""
    before = _git(repo, "rev-list", "--count", "HEAD").stdout.strip()
    proc = _git(repo, *args)
    after = _git(repo, "rev-list", "--count", "HEAD").stdout.strip()
    landed = after != before
    ok = landed == should_land
    detail = "" if ok else (f"expected {'LAND' if should_land else 'BLOCK'}, got "
                            f"{'LAND' if landed else 'BLOCK'} (rc={proc.returncode})")
    RESULTS.append((name, ok, detail))


def main() -> int:
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)

        # 1 — an ordinary commit is untouched by the gate
        repo = _make_repo(root / "clean")
        (repo / "notes.txt").write_text("docs\n"); _git(repo, "add", "-A")
        check("ordinary commit lands silently", repo, ["commit", "-m", "docs"], True)

        # 2 — risk trigger, no record at all
        repo = _make_repo(root / "norec")
        (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", "-A")
        check("risk file with NO record is BLOCKED", repo, ["commit", "-m", "add env"], False)

        # 3 — risk trigger with a properly bound record
        repo = _make_repo(root / "bound")
        (repo / ".env").write_text("SECRET=x\n"); _record(repo, "r.json", _good_record())
        _git(repo, "add", "-A")
        check("risk file WITH a bound record lands", repo, ["commit", "-m", "add env"], True)

        # 4 — ANTI-RUBBER-STAMP: well-formed record that never names the risk file
        repo = _make_repo(root / "stamp")
        (repo / ".env").write_text("SECRET=x\n")
        _record(repo, "r.json", {"diff": "some entirely different work",
                                 "checks": ["ran something"], "evidence": "pytest",
                                 "date": date.today().isoformat()})
        _git(repo, "add", "-A")
        check("RUBBER STAMP: record not naming the risk file is BLOCKED", repo,
              ["commit", "-m", "add env"], False)

        # 5 — FRESHNESS: an old record cannot be resurrected to cover new work
        repo = _make_repo(root / "stale")
        (repo / ".env").write_text("SECRET=x\n")
        rec = _good_record(); rec["date"] = (date.today() - timedelta(days=400)).isoformat()
        _record(repo, "r.json", rec); _git(repo, "add", "-A")
        check("STALE record is BLOCKED", repo, ["commit", "-m", "add env"], False)

        # 6 — EVIDENCE: "I verified it" must be distinguishable from "I ran something"
        repo = _make_repo(root / "noev")
        (repo / ".env").write_text("SECRET=x\n")
        rec = _good_record(); rec["evidence"] = ""
        _record(repo, "r.json", rec); _git(repo, "add", "-A")
        check("record with EMPTY evidence is BLOCKED", repo, ["commit", "-m", "add env"], False)

        # 7 — the human override still works (this is why the hook is commit-msg, not pre-commit)
        repo = _make_repo(root / "override")
        (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", "-A")
        check("[gate-ok: reason] override lands", repo,
              ["commit", "-m", "add env [gate-ok: verified live with the maintainer]"], True)

        # 8 — THE INDEX/WORKTREE INVERSION (found in real use). Stage a broken record, repair it on disk.
        #     The old gate validated the worktree and committed the index, so this passed while an
        #     empty record landed. Reading `git show :path` makes that unrepresentable.
        repo = _make_repo(root / "inversion")
        (repo / ".env").write_text("SECRET=x\n")
        _record(repo, "r.json", {"diff": "", "checks": [], "evidence": "", "date": "2020-01-01"})
        _git(repo, "add", "-A")
        _record(repo, "r.json", _good_record())      # repaired on disk AFTER staging
        check("INVERSION: repairing the record on disk after staging does NOT buy a pass",
              repo, ["commit", "-m", "add env"], False)

        # 9-11 — forms that used to require shell parsing. They are correct here for free.
        repo = _make_repo(root / "dasha")
        (repo / ".env").write_text("v1\n"); _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "seed [gate-ok: setup]")
        (repo / ".env").write_text("v2\n")           # tracked + modified, never staged
        check("`git commit -a` is gated (index updated before hooks run)", repo,
              ["commit", "-a", "-m", "change env"], False)

        repo = _make_repo(root / "pathspec")
        (repo / ".env").write_text("v1\n"); _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "seed [gate-ok: setup]")
        (repo / ".env").write_text("v2\n")
        check("`git commit <pathspec>` is gated", repo,
              ["commit", "-m", "change", "--", ".env"], False)

        repo = _make_repo(root / "alias")
        _git(repo, "config", "alias.ci", "commit")
        (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", "-A")
        check("an ALIAS cannot evade it (no command string is parsed)", repo,
              ["ci", "-m", "add env"], False)

        # 9b — an audit's three UNFIXABLE parser cases, replayed against the new gate.
        #      In the PreToolUse design these were live bypasses (`#` comment, heredoc, pathspec
        #      separator) and each fix spawned another. Here they are not "handled" — the gate never
        #      sees a command string, so the shape of the command cannot change the outcome. This is
        #      the evidence for the maintainer's adoption rule: OUR findings must survive, and they do.
        repo = _make_repo(root / "comment")
        (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", "-A")
        check("a `#` in the command cannot hide the commit (parser-evasion case)", repo,
              ["commit", "-m", "pass#1 add env"], False)

        repo = _make_repo(root / "heredocish")
        (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", "-A")
        check("a heredoc-shaped message cannot disarm it (parser-evasion case)", repo,
              ["commit", "-m", "cat <<'EOF'\ngit commit -m fake\nEOF"], False)

        repo = _make_repo(root / "neighbourflag")
        (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", "-A")
        check("a neighbour's -h cannot disarm it (parser-evasion case)", repo,
              ["commit", "-m", "add env && du -h .git"], False)

        # 11b — INERT-GATE REGRESSION. The shipped config carries risk_patterns only as a "//"
        #       comment key, so the gate MUST fall back to _DEFAULT_PATTERNS. Defaulting to an
        #       empty list made it match nothing and report "pass" on everything — it passed a
        #       real risk commit in production before this case existed.
        repo = _make_repo(root / "nopatterns")
        cfgp = repo / ".claude" / "harness-gates.json"
        cfg = json.loads(cfgp.read_text()); cfg.pop("risk_patterns", None)
        cfg["//risk_patterns"] = "documented as a comment, exactly like the shipped config"
        cfgp.write_text(json.dumps(cfg))
        _commit_config(repo)   # the committed tree is what the gate reads (the committed-config fix)
        (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", "-A")
        check("config with NO risk_patterns still gates (falls back to defaults)", repo,
              ["commit", "-m", "add env"], False)

        # 11c — MERGE COMMITS. A merge's staged diff is the union of the branch, so demanding one
        #       record naming every risk file across many commits is paperwork, not evidence — and
        #       each constituent was gated when it was made. Found when the gate blocked a real
        #       template merge. Non-merge commits must still be gated (the case above proves that).
        repo = _make_repo(root / "merge")
        _git(repo, "checkout", "-q", "-b", "side")
        (repo / ".env").write_text("SECRET=x\n")
        _record(repo, "r.json", _good_record()); _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "gated on the branch")
        _git(repo, "checkout", "-q", "main")
        (repo / "other.txt").write_text("x\n"); _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "unrelated")
        check("a MERGE commit is not re-gated (constituents already were)", repo,
              ["merge", "--no-ff", "-m", "merge side", "side"], True)

        # 12 — the wrapper must never brick the repo when the gate is missing (found in real use)
        repo = _make_repo(root / "missing")
        (repo / "scripts" / "harness-gates" / "commit_gate.py").unlink()
        (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", "-A")
        check("a MISSING gate script lets the commit through, never bricks the repo", repo,
              ["commit", "-m", "add env"], True)

        # 13 — per-project opt-out stays honoured
        repo = _make_repo(root / "disabled", enabled=False)
        (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", "-A")
        check("disabled config is inert", repo, ["commit", "-m", "add env"], True)

        # ---------------------------------------------------------------------------------
        # MUTATION CASES (2026-07-26 publication audit). Each one FAILS if its defect class
        # returns — they assert the OBSERVABLE consequence (what the log says, what the
        # watchdog counts, what stderr shows), never merely that a code path exists. A defect
        # that ships silently is the thing being tested against.
        # ---------------------------------------------------------------------------------

        # 14 — B3: the watchdog must COUNT a real block written by THIS gate's log format.
        #      The gate logged `block` while session_gate counted only `BLOCKED`, so a blocked
        #      commit was reported to the owner as "0 blocked" — enforcement invisible.
        repo = _make_repo(root / "watchdog")
        (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", "-A")
        _git(repo, "commit", "-m", "add env")                      # real block, real log line
        (repo / "scripts" / "harness-gates" / "session_gate.py").write_bytes(
            (HERE / "session_gate.py").read_bytes())
        (repo / "docs" / "status").mkdir(parents=True, exist_ok=True)
        health = subprocess.run(
            [sys.executable, "-c",
             "import sys;sys.path.insert(0,'scripts/harness-gates');"
             "from pathlib import Path;import session_gate as s;"
             "print(s._gate_health(Path('.')))"],
            cwd=repo, text=True, capture_output=True).stdout
        _assert("watchdog COUNTS a real block from the current log format",
                "0 blocked" not in health and "blocked" in health,
                f"watchdog said: {health.strip()!r}")

        # 15 — B2: an erroring gate must be LOUD and logged as ERROR, never as `pass`.
        #      Silently logging `pass` made a broken gate indistinguishable from a passing one,
        #      which is the exact ambiguity the log exists to remove.
        repo = _make_repo(root / "failopen")
        cfgp = repo / ".claude" / "harness-gates.json"
        cfg = json.loads(cfgp.read_text()); cfg.pop("fail_closed", None)   # decreed DEFAULT
        cfgp.write_text(json.dumps(cfg))
        # COMMIT the config: since the committed-config fix the gate reads its config from the committed
        # tree, not the worktree, so an on-disk-only edit is (correctly) ignored.
        _commit_config(repo)
        gp = repo / "scripts" / "harness-gates" / "commit_gate.py"
        gp.write_text(gp.read_text().replace(
            "             forced: str | None = None) -> tuple[bool, str, str]:",
            "             forced: str | None = None) -> tuple[bool, str, str]:\n"
            "    raise RuntimeError('injected gate fault')"))
        (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", "-A")
        before = _git(repo, "rev-list", "--count", "HEAD").stdout.strip()
        proc = _git(repo, "commit", "-m", "add env")
        landed = _git(repo, "rev-list", "--count", "HEAD").stdout.strip() != before
        logtxt = (repo / "docs" / "status" / "verification-gate.log").read_text()
        _assert("default fail-open: an ERRORING gate allows the commit (never locks you out)",
                landed, f"commit was blocked by default (rc={proc.returncode})")
        _assert("fail-open is LOUD on stderr, not silent",
                "ERROR" in proc.stderr.upper(), f"stderr was: {proc.stderr.strip()!r}")
        _assert("a fail-open crash logs FAIL-OPEN, never `pass` (deconflated from ERROR 2026-07-27)",
                "\tFAIL-OPEN\t" in logtxt and "\tpass\t" not in logtxt.splitlines()[-1],
                f"last log line: {logtxt.splitlines()[-1]!r}")
        _assert("watchdog SEES the fail-open (UNEXAMINED warning)",
                "fail-open: 1" in subprocess.run(
                    [sys.executable, "-c",
                     "import sys;sys.path.insert(0,'%s');from pathlib import Path;"
                     "import session_gate as s;print(s._gate_health(Path('.')))"
                     % str(HERE),
                     ], cwd=repo, text=True, capture_output=True).stdout,
                "watchdog did not report the error count")

        # 16 — fail_closed:true must still be available as an EXPLICIT opt-in.
        repo = _make_repo(root / "failclosed")          # _make_repo writes fail_closed: True
        gp = repo / "scripts" / "harness-gates" / "commit_gate.py"
        gp.write_text(gp.read_text().replace(
            "             forced: str | None = None) -> tuple[bool, str, str]:",
            "             forced: str | None = None) -> tuple[bool, str, str]:\n"
            "    raise RuntimeError('injected gate fault')"))
        (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", "-A")
        check("explicit fail_closed:true still blocks on gate error", repo,
              ["commit", "-m", "add env"], False)

        # 17 — the override must be logged under its OWN verdict, or the "who watches the
        #      watchman" abuse counter can never fire (it was being logged as `pass`).
        repo = _make_repo(root / "overridelog")
        (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", "-A")
        _git(repo, "commit", "-m", "add env [gate-ok: audited]")
        logtxt = (repo / "docs" / "status" / "verification-gate.log").read_text()
        _assert("an override is logged as `override`, so abuse stays countable",
                "\toverride\t" in logtxt, f"log was: {logtxt.strip()!r}")

        # 18 — M6: a MISSING secret-scan.sh must warn, never brick ordinary commits.
        repo = _make_repo(root / "noscanner")
        shim = repo / "scripts" / "git-hooks" / "pre-commit"
        shim.write_bytes((HERE.parent / "git-hooks" / "pre-commit").read_bytes())
        shim.chmod(0o755)                                  # scanner deliberately absent
        (repo / "notes.txt").write_text("ordinary\n"); _git(repo, "add", "-A")
        before = _git(repo, "rev-list", "--count", "HEAD").stdout.strip()
        proc = _git(repo, "commit", "-m", "docs")
        _assert("a MISSING secret-scan.sh warns instead of bricking the commit",
                _git(repo, "rev-list", "--count", "HEAD").stdout.strip() != before,
                f"commit was bricked (rc={proc.returncode}): {proc.stderr.strip()!r}")
        _assert("the missing scanner is announced, not silent",
                "secret-scan" in proc.stderr, f"stderr was: {proc.stderr.strip()!r}")

        # 19 — M7: with the commit-msg gate NOT installed, the PreToolUse tripwire must make
        #      that absence LOUD. It fell through silently, so "the absence is loud" was false.
        repo = _make_repo(root / "tripwire")
        _git(repo, "config", "--unset", "core.hooksPath")
        payload = json.dumps({"tool_name": "Bash",
                              "tool_input": {"command": "git commit -m 'x'"}})
        tw = subprocess.run([sys.executable, str(HERE / "verification_gate.py")],
                            cwd=repo, input=payload, text=True, capture_output=True)
        _assert("tripwire WARNS when the commit-msg gate is not installed",
                "not installed" in tw.stderr.lower() or "NOT installed" in tw.stderr,
                f"tripwire stderr was: {tw.stderr.strip()!r}")

        # 19b — m15: the two gates must agree on the freshness window. They silently disagreed by
        #       11 days (14 vs 3), so the same record vouched for a commit through one gate and
        #       not the other. Neither suite noticed, because both only ever exercised one gate.
        sys.path.insert(0, str(HERE))
        import commit_gate as _cg, verification_gate as _vg
        import inspect as _inspect
        vg_default = None
        for ln in _inspect.getsource(_vg).splitlines():
            if 'cfg.get("record_max_age_days"' in ln:
                vg_default = int(ln.rstrip(") ").rsplit(",", 1)[-1].strip(" )"))
                break
        _assert("both gates agree on the record freshness window",
                vg_default is not None and vg_default == _cg.DEFAULT_MAX_AGE_DAYS,
                f"commit_gate={_cg.DEFAULT_MAX_AGE_DAYS} vs verification_gate={vg_default}")

        # ---------------------------------------------------------------------------------
        # HARDENING CASES. Same rule as above: assert the
        # observable consequence, and each was verified to FAIL when its defect is restored.
        # ---------------------------------------------------------------------------------

        # 21 — B1: a NON-EXECUTABLE hook must be caught. Git silently refuses to run one, so
        #      `.is_file()` reported a healthy gate while a .env commit with no record landed,
        #      unlogged, with the tripwire silent. This is an audit reproduction, inverted.
        repo = _make_repo(root / "execbit")
        for shim in (repo / "scripts" / "git-hooks").iterdir():
            shim.chmod(0o644)
        (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", "-A")
        before = _git(repo, "rev-list", "--count", "HEAD").stdout.strip()
        _git(repo, "commit", "-m", "add env")
        landed_unrun = _git(repo, "rev-list", "--count", "HEAD").stdout.strip() != before
        sg = repo / "scripts" / "harness-gates" / "session_gate.py"
        sg.write_bytes((HERE / "session_gate.py").read_bytes())
        (repo / "scripts" / "harness-gates" / "verification_gate.py").write_bytes(
            (HERE / "verification_gate.py").read_bytes())

        def _sig(fn: str) -> str:
            return subprocess.run(
                [sys.executable, "-c",
                 "import sys;sys.path.insert(0,'scripts/harness-gates');from pathlib import Path;"
                 f"import session_gate as s;print(s.{fn}(Path('.')))"],
                cwd=repo, text=True, capture_output=True).stdout.strip()

        # Signal 1: the health line must say DOWN, not "alive".
        health = _sig("_gate_health")
        _assert("SIGNAL 1/3: health line reports a non-executable hook as DOWN",
                "DOWN" in health and "NOT EXECUTABLE" in health.upper(),
                f"health said: {health!r}")
        # Signal 2: the installer must repair the bit (or say DOWN), never claim "installed".
        for shim in (repo / "scripts" / "git-hooks").iterdir():
            shim.chmod(0o644)
        note = _sig("_ensure_commit_gate_installed")
        repaired = os.access(repo / "scripts" / "git-hooks" / "commit-msg", os.X_OK)
        _assert("SIGNAL 2/3: installer repairs the execute bit and says so",
                repaired and ("repaired" in note.lower() or "DOWN" in note),
                f"repaired={repaired}, note={note!r}")
        # Signal 3: the PreToolUse tripwire must not fall silent on an unrunnable hook.
        for shim in (repo / "scripts" / "git-hooks").iterdir():
            shim.chmod(0o644)
        tw = subprocess.run([sys.executable, str(HERE / "verification_gate.py")], cwd=repo,
                            input=json.dumps({"tool_name": "Bash",
                                              "tool_input": {"command": "git commit -m x"}}),
                            text=True, capture_output=True)
        _assert("SIGNAL 3/3: tripwire is not silent when the hook cannot run",
                tw.stderr.strip() != "", f"tripwire stderr was empty (rc={tw.returncode})")
        _assert("(context) an unrunnable hook really does let a risk commit through",
                landed_unrun, "the 0644 hook still blocked — fixture did not reproduce B1")

        # 22 — B2: content staged DURING a merge is gated. This is an audit reproduction
        #      verbatim (merge --no-commit, then poison commit_gate.py itself); it landed before
        #      and logged "constituents were gated at their own boundaries", which was false.
        repo = _make_repo(root / "mergedelta")
        # The fixture's default patterns cover .env/auth.py/.claude — widen to the gate's own
        # directory so poisoning commit_gate.py is a risk trigger here, exactly as it is in a
        # real harness project (this is the file an audit landed unreviewed).
        cfgp = repo / ".claude" / "harness-gates.json"
        cfg = json.loads(cfgp.read_text())
        cfg["risk_patterns"] = cfg["risk_patterns"] + [r"(^|/)scripts/harness-gates/"]
        cfgp.write_text(json.dumps(cfg)); _commit_config(repo)
        _git(repo, "checkout", "-q", "-b", "side")
        (repo / "notes.txt").write_text("harmless\n"); _git(repo, "add", "notes.txt")
        _git(repo, "commit", "-q", "-m", "nothing risky")
        _git(repo, "checkout", "-q", "main")
        (repo / "other.txt").write_text("x\n"); _git(repo, "add", "other.txt")
        _git(repo, "commit", "-q", "-m", "unrelated")
        _git(repo, "merge", "--no-commit", "--no-ff", "side")
        gp = repo / "scripts" / "harness-gates" / "commit_gate.py"
        gp.write_text(gp.read_text() + "\n# NEUTERED\n")      # never on any branch
        _git(repo, "add", "-A")
        check("POISONED MERGE: risk content staged during a merge is BLOCKED", repo,
              ["commit", "-m", "merge side"], False)

        # 23 — the merge exemption must still hold for a CLEAN merge, or people route around it.
        repo = _make_repo(root / "mergeclean")
        _git(repo, "checkout", "-q", "-b", "side")
        (repo / ".env").write_text("SECRET=x\n"); _record(repo, "r.json", _good_record())
        _git(repo, "add", "-A"); _git(repo, "commit", "-q", "-m", "gated on the branch")
        _git(repo, "checkout", "-q", "main")
        (repo / "other.txt").write_text("x\n"); _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "unrelated")
        check("a CLEAN merge is still not re-gated", repo,
              ["merge", "--no-ff", "-m", "merge side", "side"], True)
        logtxt = (repo / "docs" / "status" / "verification-gate.log").read_text()
        _assert("the merge log line is TRUTHFUL about what was checked",
                "matches the mechanical merge" in logtxt,
                f"last log line: {logtxt.splitlines()[-1]!r}")

        # 23b — the delta must NARROW, not just exist: a merge carrying risk files that were
        #       already gated on the branch, plus a benign edit made during the merge, must LAND.
        #       Without narrowing, the gate would demand one record naming everything on the
        #       branch — the paperwork problem the exemption exists to prevent, and the reason
        #       people reach for --no-verify. (Mutating `files = delta` away is not a security
        #       regression — it over-blocks — so only this case detects it.)
        #       The branch's own record is deliberately STALE — it was valid when that commit was
        #       made weeks ago, and it travels into the merge. Gating the FULL staged set would
        #       therefore block this merge for lacking fresh evidence about work that was already
        #       gated; only narrowing to the delta lets it through. That asymmetry is what makes
        #       this case able to detect the narrowing being removed.
        repo = _make_repo(root / "mergenarrow")
        _git(repo, "checkout", "-q", "-b", "side")
        (repo / ".env").write_text("SECRET=x\n")
        old = (date.today() - timedelta(days=90)).isoformat()
        _record(repo, "r.json", {**_good_record(), "date": old})
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "gated when it was made [gate-ok: fresh at the time]")
        _git(repo, "checkout", "-q", "main")
        (repo / "other.txt").write_text("x\n"); _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "unrelated")
        _git(repo, "merge", "--no-commit", "--no-ff", "side")
        (repo / "notes.txt").write_text("a benign note written while resolving\n")
        _git(repo, "add", "-A")
        check("a merge's already-gated risk files need no NEW record (delta narrows)", repo,
              ["commit", "-m", "merge side"], True)

        # 24 — M2: the off-switch must not be traceless. Editing the untracked worktree config to
        #      {"enabled": false} previously disabled the gate persistently with NO log line.
        repo = _make_repo(root / "offswitch")
        cfgp = repo / ".claude" / "harness-gates.json"
        cfg = json.loads(cfgp.read_text()); cfg["enabled"] = False
        cfgp.write_text(json.dumps(cfg))                       # on disk only — never committed
        (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", ".env")
        check("a WORKTREE-ONLY disable does not switch the gate off", repo,
              ["commit", "-m", "add env"], False)

        # 25 — a COMMITTED opt-out is honoured (it is a real project decision), but logged.
        repo = _make_repo(root / "offswitch2")
        cfgp = repo / ".claude" / "harness-gates.json"
        cfg = json.loads(cfgp.read_text()); cfg["enabled"] = False
        cfgp.write_text(json.dumps(cfg)); _commit_config(repo)
        (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", ".env")
        _git(repo, "commit", "-m", "add env")
        logtxt = (repo / "docs" / "status" / "verification-gate.log").read_text()
        _assert("a committed opt-out is logged as `disabled`, not silent",
                "\tdisabled\t" in logtxt, f"log was: {logtxt.strip()!r}")

        # 26 — M1: the stale-repertoire nag must be ABLE to fire. It used a date as a git
        #      revision, so `gap` was always empty and the branch was unreachable dead code.
        repo = _make_repo(root / "repertoire")
        cards = repo / "docs" / "strategies"
        cards.mkdir(parents=True, exist_ok=True)
        (cards / "a-card.md").write_text("---\nname: a-card\ntrigger: something\n---\nbody\n")
        _git(repo, "add", "-A"); _git(repo, "commit", "-q", "-m", "add a card")
        for i in range(9):                                     # push past the threshold
            (repo / f"f{i}.txt").write_text("x\n")
            _git(repo, "add", f"f{i}.txt"); _git(repo, "commit", "-q", "-m", f"work {i}")
        (repo / "scripts" / "harness-gates" / "session_gate.py").write_bytes(
            (HERE / "session_gate.py").read_bytes())
        rep = subprocess.run(
            [sys.executable, "-c",
             "import sys;sys.path.insert(0,'scripts/harness-gates');from pathlib import Path;"
             "import session_gate as s;print(s._capture_health(Path('.')))"],
            cwd=repo, text=True, capture_output=True).stdout
        _assert("the stale-repertoire nag CAN fire (9 commits since the last card)",
                "commits since" in rep, f"repertoire line was: {rep.strip()!r}")

        # 20 — M8/doc-truth: the shipped example record must actually SATISFY the gate. A
        #      documented schema that the gate rejects is worse than none — it sends a
        #      contributor's first PR into a block with a "correct" file in hand.
        #      VERBATIM, all four axes. The earlier version overwrote `date` and `diff` before
        #      staging, so it only ever exercised 2 of the 4 rules the gate enforces — rotting the
        #      shipped example's date or dropping its risk-path names left the suite green
        #      (an audit finding). The example ships a RELATIVE date marker that the
        #      gate resolves at read time, so it cannot expire on a shelf either.
        EXAMPLE = (HERE.parent.parent / "docs" / "status" / "verification" / "example.json")
        example = json.loads(EXAMPLE.read_text())
        # The date is the ONE field a copier must fill, so it ships as an obvious placeholder.
        # A fixed real date rots on the shelf (the shipped 2026-07-26 would have started failing
        # 2026-07-29 with a confusing "is 10 days old"); a placeholder fails immediately with
        # '"date" is not YYYY-MM-DD', which says what to do. Deliberately NOT solved by teaching
        # the gate a magic "TODAY" value — that would be a permanent freshness bypass available
        # to every record, which is exactly the rubber stamp the binding rules exist to stop.
        _assert("the shipped example's date is a placeholder that cannot expire",
                example.get("date") == "YYYY-MM-DD",
                f"example ships a fixed date that will rot: {example.get('date')!r}")
        rp = _make_repo(root / "exampleverbatim")
        (rp / ".env").write_text("SECRET=x\n")
        _record(rp, "r.json", example); _git(rp, "add", "-A")
        check("the example VERBATIM is rejected (its date placeholder is unfilled)", rp,
              ["commit", "-m", "add env"], False)

        repo = _make_repo(root / "exampledoc")
        # Fill ONLY the documented placeholder; every other field stays exactly as shipped. The
        # example names .env and commit_gate.py, so stage exactly those — the binding must be real.
        example_filled = {**example, "date": date.today().isoformat()}
        (repo / ".env").write_text("SECRET=x\n")
        (repo / "scripts" / "harness-gates" / "commit_gate.py").write_text(
            (repo / "scripts" / "harness-gates" / "commit_gate.py").read_text() + "\n# edit\n")
        _record(repo, "r.json", example_filled)
        _git(repo, "add", "-A")
        check("the SHIPPED example, date filled in, satisfies the real gate", repo,
              ["commit", "-m", "add env + gate edit"], True)

        # 20b — and it must be the example's CONTENT doing the work: rot each of the four axes in
        #       turn and the gate must reject it. Without this, "the example works" could be true
        #       for reasons unrelated to the fields we document.
        example = example_filled
        for axis, mutate in (
            ("date", lambda r: {**r, "date": "2020-01-01"}),
            ("risk-path names", lambda r: {**r, "diff": "unrelated work", "files": []}),
            ("evidence", lambda r: {**r, "evidence": ""}),
            ("checks", lambda r: {**r, "checks": []}),
        ):
            rp = _make_repo(root / f"exrot-{axis.split()[0]}")
            (rp / ".env").write_text("SECRET=x\n")
            (rp / "scripts" / "harness-gates" / "commit_gate.py").write_text(
                (rp / "scripts" / "harness-gates" / "commit_gate.py").read_text() + "\n# edit\n")
            _record(rp, "r.json", mutate(example)); _git(rp, "add", "-A")
            check(f"example with rotted {axis} is REJECTED", rp,
                  ["commit", "-m", "add env + gate edit"], False)

    # ------------------------------------------------------------------ #
    # 24-27 — THE CROSS-PROJECT DEFECTS (2026-07-27, ported from the orchestration project's
    # 2026-07-26 hardening; delivered via bus message seq 8 and re-fixed here at the source per
    # the harness-ownership design note). Each was live in this tree until today; these cases keep them closed.
    # ------------------------------------------------------------------ #

    # 24 — DELETION. `--diff-filter=ACMR` dropped deletions ("a deleted file cannot carry a
    #      risk") — backwards: deleting an access-control file or a hook IS the risky edit, and a
    #      delete-only commit logged "nothing staged" and passed.
    repo = _make_repo(root / "delrisk")
    (repo / ".env").write_text("SECRET=x\n"); _record(repo, "r.json", _good_record())
    _git(repo, "add", "-A"); _git(repo, "commit", "-q", "-m", "seed [gate-ok: setup]")
    _git(repo, "rm", "-q", ".env")
    check("DELETING a risk file is gated (a deletion is a change)", repo,
          ["commit", "-m", "drop env"], False)

    # 25 — SELF-DISABLE BY DELETION. The commit that removes the config must not be the one
    #      commit the gate cannot see. Judged under HEAD's rules (the ones in force).
    repo = _make_repo(root / "delcfg")
    _commit_config(repo)
    _git(repo, "rm", "-q", ".claude/harness-gates.json")
    check("DELETING the gate config is itself gated", repo,
          ["commit", "-m", "drop gate config"], False)

    # 26 — SELF-DISABLE BY EDIT. Same hole through the front door: stage enabled:false.
    repo = _make_repo(root / "offcfg")
    _commit_config(repo)
    cfgp = repo / ".claude" / "harness-gates.json"
    cfg = json.loads(cfgp.read_text()); cfg["enabled"] = False
    cfgp.write_text(json.dumps(cfg)); _git(repo, "add", "-A")
    check("DISABLING the gate in a commit is itself gated (forced trigger)", repo,
          ["commit", "-m", "turn gate off"], False)

    # 27 — THE SHIMS ARE SELF-GATED. scripts/git-hooks/ is in the default risk patterns now;
    #      an edit to the wrapper that invokes the gate needs a record like any other risk path.
    repo = _make_repo(root / "shims")
    cfgp = repo / ".claude" / "harness-gates.json"
    cfg = json.loads(cfgp.read_text()); cfg.pop("risk_patterns", None)
    cfgp.write_text(json.dumps(cfg))          # fall back to _DEFAULT_PATTERNS
    _git(repo, "add", "-A"); _git(repo, "commit", "-q", "-m", "use defaults [gate-ok: setup]")
    shim = repo / "scripts" / "git-hooks" / "commit-msg"
    shim.write_text(shim.read_text() + "\n# an edit that still invokes the gate\n")
    _git(repo, "add", "-A")
    check("editing the HOOK SHIM that invokes the gate is itself gated", repo,
          ["commit", "-m", "tweak shim"], False)

    # 27b — KNOWN LIMIT, asserted rather than hidden: REPLACING the shim with `exit 0` lands,
    #       because git runs hooks from the worktree — disarmed before it is asked. Closed one
    #       boundary out, at pre-push (push_gate.py, D30); this records the commit-side truth.
    repo = _make_repo(root / "shimkill")
    (repo / "scripts" / "git-hooks" / "commit-msg").write_text("#!/bin/sh\nexit 0\n")
    _git(repo, "add", "-A")
    check("KNOWN LIMIT: replacing the shim with `exit 0` disarms it for that same commit "
          "(caught at pre-push instead)", repo, ["commit", "-m", "sabotage shim"], True)

    print("commit gate — real commits, real repos")
    print("-" * 62)
    passed = 0
    for name, ok, detail in RESULTS:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        if detail:
            print(f"        {detail}")
        passed += ok
    print("-" * 62)
    print(f"  {passed}/{len(RESULTS)} passed")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
