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

HOW (same shape as evaluator_tripwire_test.py)
    The cases are grouped by FIXTURE — one throwaway repository per group, named after the temp
    subdirectory it builds (`_g_clean` builds `root / "clean"`) — and the groups RUN CONCURRENTLY in
    a thread pool (`GROUPS`, one `_g_*` function each), because nearly all of the wall time here is
    spent waiting on child git processes rather than on Python itself. A block that deliberately
    reuses the previous fixture (a second commit against the same repo) or a value computed by an
    earlier block stays in that block's function — the boundary is the DATA, not the line count.
    Each group collects into its OWN results list (`_CURRENT`), and those lists are concatenated in
    GROUP-DEFINITION order before printing, so the report is byte-identical to a sequential run no
    matter which group finishes first.

THE ADOPTION RULE (2026-07-25): our findings must still hold after taking anything from another
    project. These cases encode OUR results — anti-rubber-stamp binding, freshness, the override,
    the index/worktree inversion — so any future port has to satisfy them or be changed.

RUN:  python3 scripts/harness-gates/commit_gate_test.py     (exit 0 = all pass)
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
#: to RESULTS", so a check()/_assert() call made outside a group still lands somewhere visible.
_CURRENT = threading.local()


def _bucket() -> list[tuple[str, bool, str]]:
    b = getattr(_CURRENT, "results", None)
    return RESULTS if b is None else b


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
        # MATCHES PRODUCTION (.claude/harness-gates.json is false). It was True, and the
        # independent review measured the cost: with the gate replaced by a hard crash the suite
        # still scored 40/82, because under fail-closed a CRASH also blocks and "did history grow"
        # cannot tell a rule that fired from an implementation that exploded. 25 blocking
        # assertions reported PASS about rules that were not running. The comment defending the
        # old value claimed 60 cases depended on it; measured, it was ONE — the case below that
        # sets fail_closed itself, which owns its own fixture. Off by sixty.
        "fail_closed": False,
        "risk_patterns": [r"(^|/)\.env$", r"(^|/)auth\.py$", r"(^|/)\.claude/settings\.json$"],
        # Explicit since 2026-08-06: risk_patterns now WIDENS the built-in defaults by default, so a
        # fixture that wants ONLY these three must say so. Without this every `add -A` here would
        # sweep in .claude/ and scripts/ paths the fixtures' records do not name, and 11 cases would
        # fail on the anti-rubber-stamp coverage rule rather than on what they actually test.
        "risk_patterns_replace": True,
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
    _bucket().append((name, ok, "" if ok else detail))


def check(name: str, repo: Path, args: list[str], should_land: bool) -> None:
    """Run a real commit and assert on whether history grew — the only honest oracle here."""
    before = _git(repo, "rev-list", "--count", "HEAD").stdout.strip()
    proc = _git(repo, *args)
    after = _git(repo, "rev-list", "--count", "HEAD").stdout.strip()
    landed = after != before
    ok = landed == should_land
    detail = "" if ok else (f"expected {'LAND' if should_land else 'BLOCK'}, got "
                            f"{'LAND' if landed else 'BLOCK'} (rc={proc.returncode})")
    _bucket().append((name, ok, detail))


def check_blocked_because(name: str, repo: Path, args: list[str], needle: str) -> None:
    """A blocking case with a SECOND oracle: the gate must also SAY WHY it blocked.

    WHY THIS EXISTS (independent review 2026-08-01, F-3 — reproduced before the change shipped).
    `_make_repo` builds fixtures with `"fail_closed": True`, which is the OPPOSITE of this repo's
    production `.claude/harness-gates.json`. Under fail-closed a gate that CRASHES also blocks, so
    "did history grow" — check()'s only oracle — cannot tell a rule that fired from an
    implementation that exploded. Measured: a mutant making the missing-`failure_class` branch
    unreachable (so the very next line raises KeyError) still scored 78/78 under the shipped
    fixtures, and 74/78 once the fixture posture matched production. The suite's single most
    important case — the maintainer's core criterion that OMISSION MUST FAIL THE GATE — could not fail.

    Asserting on the reason string discriminates: a crash never prints the specific complaint.

    THE POSTURE CLAIM IN THE FIRST VERSION OF THIS DOCSTRING WAS WRONG and is withdrawn. It said the
    fixtures were "deliberately left at True (60 inherited cases depend on it)". Measured: exactly
    ONE case depended on it — off by sixty, asserted rather than counted, which is the discipline-#6
    failure this file documents elsewhere. `_make_repo` now writes production's `fail_closed: False`
    and `_g_failclosed` sets True in its own fixture. Under the production posture a crash ALLOWS,
    so this helper is still needed: it catches the crash-instead-of-rule case from the other side.
    Residual, stated: cases expecting a commit to LAND remain crash-insensitive under this posture —
    a gate replaced by an unconditional raise still scores 37/95, and those 37 are the LAND
    assertions.
    """
    before = _git(repo, "rev-list", "--count", "HEAD").stdout.strip()
    proc = _git(repo, *args)
    after = _git(repo, "rev-list", "--count", "HEAD").stdout.strip()
    landed = after != before
    said = needle in ((proc.stdout or "") + (proc.stderr or ""))
    ok = (not landed) and said
    if landed:
        detail = f"expected BLOCK, got LAND (rc={proc.returncode})"
    elif not said:
        detail = (f"blocked, but never said why — {needle!r} absent from the gate's output "
                  f"(a crash blocks too under fail_closed; that is the defect this catches)")
    else:
        detail = ""
    _bucket().append((name, ok, detail))


def _g_clean(root: Path) -> None:
    # 1 — an ordinary commit is untouched by the gate
    repo = _make_repo(root / "clean")
    (repo / "notes.txt").write_text("docs\n"); _git(repo, "add", "-A")
    check("ordinary commit lands silently", repo, ["commit", "-m", "docs"], True)


def _g_norec(root: Path) -> None:
    # 2 — risk trigger, no record at all
    repo = _make_repo(root / "norec")
    (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", "-A")
    check("risk file with NO record is BLOCKED", repo, ["commit", "-m", "add env"], False)


def _g_bound(root: Path) -> None:
    # 3 — risk trigger with a properly bound record
    repo = _make_repo(root / "bound")
    (repo / ".env").write_text("SECRET=x\n"); _record(repo, "r.json", _good_record())
    _git(repo, "add", "-A")
    check("risk file WITH a bound record lands", repo, ["commit", "-m", "add env"], True)


def _g_stamp(root: Path) -> None:
    # 4 — ANTI-RUBBER-STAMP: well-formed record that never names the risk file
    repo = _make_repo(root / "stamp")
    (repo / ".env").write_text("SECRET=x\n")
    _record(repo, "r.json", {"diff": "some entirely different work",
                             "checks": ["ran something"], "evidence": "pytest",
                             "date": date.today().isoformat()})
    _git(repo, "add", "-A")
    check("RUBBER STAMP: record not naming the risk file is BLOCKED", repo,
          ["commit", "-m", "add env"], False)


def _g_stale(root: Path) -> None:
    # 5 — FRESHNESS: an old record cannot be resurrected to cover new work
    repo = _make_repo(root / "stale")
    (repo / ".env").write_text("SECRET=x\n")
    rec = _good_record(); rec["date"] = (date.today() - timedelta(days=400)).isoformat()
    _record(repo, "r.json", rec); _git(repo, "add", "-A")
    check("STALE record is BLOCKED", repo, ["commit", "-m", "add env"], False)


def _g_noev(root: Path) -> None:
    # 6 — EVIDENCE: "I verified it" must be distinguishable from "I ran something"
    repo = _make_repo(root / "noev")
    (repo / ".env").write_text("SECRET=x\n")
    rec = _good_record(); rec["evidence"] = ""
    _record(repo, "r.json", rec); _git(repo, "add", "-A")
    check("record with EMPTY evidence is BLOCKED", repo, ["commit", "-m", "add env"], False)


def _g_override(root: Path) -> None:
    # 7 — the human override still works (this is why the hook is commit-msg, not pre-commit)
    repo = _make_repo(root / "override")
    (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", "-A")
    check("[gate-ok: reason] override lands", repo,
          ["commit", "-m", "add env [gate-ok: verified live with the maintainer]"], True)


def _g_inversion(root: Path) -> None:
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


def _g_recordpath(root: Path) -> None:
    """8b — WHAT COUNTS AS A RECORD PATH, at this boundary (round 6, m0142).

    `staged_records` calls the shared `verification_gate.is_record_path`; these cases prove it is
    CALLED, which the predicate's own unit cases in gate_test.py cannot show. Round 6 dropped this
    site's `continue` to `pass` and every mapped suite stayed green — so any staged JSON became a
    record candidate and a risky commit could vouch for itself with a lockfile.

    Both cases use a PERFECTLY BOUND record body, so nothing but the PATH can be the reason the
    gate refuses. If either starts passing, the filter has been widened, not the record improved.
    """
    repo = _make_repo(root / "recordpath")
    (repo / ".env").write_text("SECRET=x\n")
    (repo / "package.json").write_text(json.dumps(_good_record()))   # right shape, wrong place
    _git(repo, "add", "-A")
    check_blocked_because(
        "a bound record staged OUTSIDE the verification dir buys nothing (package.json)",
        repo, ["commit", "-m", "add env"], "no verification record staged under")

    # Same fixture, second commit: right place, wrong extension.
    (repo / "package.json").unlink()
    d = repo / "docs" / "status" / "verification"
    d.mkdir(parents=True, exist_ok=True)
    (d / "record.txt").write_text(json.dumps(_good_record()))
    _git(repo, "add", "-A")
    check_blocked_because(
        "a bound record staged INSIDE the dir but not .json buys nothing (record.txt)",
        repo, ["commit", "-m", "add env"], "no verification record staged under")

    # ...and the control: move the identical bytes to a real record path and the commit lands.
    # Without this, both cases above would still pass if the gate had simply stopped working.
    (d / "record.txt").unlink()
    _record(repo, "r.json", _good_record())
    _git(repo, "add", "-A")
    check("...and the SAME bytes at a real record path do land", repo,
          ["commit", "-m", "add env"], True)


def _g_dasha(root: Path) -> None:
    # 9-11 — forms that used to require shell parsing. They are correct here for free.
    repo = _make_repo(root / "dasha")
    (repo / ".env").write_text("v1\n"); _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "seed [gate-ok: setup]")
    (repo / ".env").write_text("v2\n")           # tracked + modified, never staged
    check("`git commit -a` is gated (index updated before hooks run)", repo,
          ["commit", "-a", "-m", "change env"], False)


def _g_pathspec(root: Path) -> None:
    repo = _make_repo(root / "pathspec")
    (repo / ".env").write_text("v1\n"); _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "seed [gate-ok: setup]")
    (repo / ".env").write_text("v2\n")
    check("`git commit <pathspec>` is gated", repo,
          ["commit", "-m", "change", "--", ".env"], False)


def _g_alias(root: Path) -> None:
    repo = _make_repo(root / "alias")
    _git(repo, "config", "alias.ci", "commit")
    (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", "-A")
    check("an ALIAS cannot evade it (no command string is parsed)", repo,
          ["ci", "-m", "add env"], False)


def _g_comment(root: Path) -> None:
    # 9b — an audit's three UNFIXABLE parser cases, replayed against the new gate.
    #      In the PreToolUse design these were live bypasses (`#` comment, heredoc, pathspec
    #      separator) and each fix spawned another. Here they are not "handled" — the gate never
    #      sees a command string, so the shape of the command cannot change the outcome. This is
    #      the evidence for the maintainer's adoption rule: OUR findings must survive, and they do.
    repo = _make_repo(root / "comment")
    (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", "-A")
    check("a `#` in the command cannot hide the commit (parser-evasion case)", repo,
          ["commit", "-m", "pass#1 add env"], False)


def _g_heredocish(root: Path) -> None:
    repo = _make_repo(root / "heredocish")
    (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", "-A")
    check("a heredoc-shaped message cannot disarm it (parser-evasion case)", repo,
          ["commit", "-m", "cat <<'EOF'\ngit commit -m fake\nEOF"], False)


def _g_neighbourflag(root: Path) -> None:
    repo = _make_repo(root / "neighbourflag")
    (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", "-A")
    check("a neighbour's -h cannot disarm it (parser-evasion case)", repo,
          ["commit", "-m", "add env && du -h .git"], False)


def _g_widen(root: Path) -> None:
    # 11c — risk_patterns WIDENS, IT DOES NOT REPLACE. Ported 2026-08-06 from the orchestration
    #       project, which found it by RUNNING it. The shipped config says "Add project-specific
    #       paths here to WIDEN"; _DEFAULT_PATTERNS says "Widen in .claude/harness-gates.json,
    #       never here." The code said `cfg.get("risk_patterns") or _DEFAULT_PATTERNS` — REPLACE.
    #       So a project following its own documentation silently stopped gating .env, secrets/,
    #       .claude/, settings.json, hooks/, scripts/git-hooks/, scripts/qas/, scripts/learning/,
    #       auth, migration, deploy and billing — every omission this default list was painstakingly
    #       extended to cover, undone by one config key. THIS WAS SHIPPING PUBLICLY.
    #       It hid because 11b above only ever tested the ABSENT key, and the fixtures SET it.
    repo = _make_repo(root / "widen")
    cfgp = repo / ".claude" / "harness-gates.json"
    cfg = json.loads(cfgp.read_text())
    cfg["risk_patterns"] = [r"(^|/)src/billing/"]      # a plausible project-specific addition
    cfg.pop("risk_patterns_replace", None)             # the ordinary consumer case: no escape asked
    cfgp.write_text(json.dumps(cfg))
    _commit_config(repo)
    (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", ".env")
    check("project risk_patterns WIDEN the defaults, they do not replace them", repo,
          ["commit", "-m", "add env"], False)


def _g_badpattern(root: Path) -> None:
    # 11d — A MALFORMED PATTERN IS NEVER A SILENT PASS. _risk_matches/_risk_files did
    #       `except re.error: continue`, so an uncompilable pattern was silently dropped and an
    #       all-malformed list matched nothing — the gate wrote a clean `pass`, indistinguishable
    #       from a safe commit and counted as healthy by the watchdog. Same class this harness
    #       already closed for CRASHES, reached through a typo in config instead of an exception.
    repo = _make_repo(root / "badpattern")
    cfgp = repo / ".claude" / "harness-gates.json"
    cfg = json.loads(cfgp.read_text())
    cfg["risk_patterns"] = ["[unclosed"]
    cfgp.write_text(json.dumps(cfg))
    _commit_config(repo)
    (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", ".env")
    # This repo's production posture is fail_closed: FALSE — a gate that cannot evaluate its policy
    # lets the commit LAND, loudly. That is the deliberate seatbelt-not-wall choice and this case
    # does not relitigate it. What must never happen is the commit being recorded as a clean `pass`,
    # because that is what makes a disarmed gate read as a healthy one in the watchdog banner.
    _git(repo, "commit", "-m", "add env")
    verdict = (repo / "docs" / "status" / "verification-gate.log").read_text().strip().splitlines()[-1].split("\t")[1]
    _assert("a malformed risk pattern is never recorded as a clean `pass`",
                verdict != "pass",
                f"gate logged verdict {verdict!r} for a commit it could not actually evaluate")


def _g_replace_empty(root: Path) -> None:
    # 11e — THE ESCAPE MAY NOT EVALUATE TO NOTHING. Narrowing is still supported, by name
    #       (`risk_patterns_replace: true`) — this repo needs it, because _detector_repo narrows so
    #       the risk list cannot overlap the detector paths. But asking to replace the built-in
    #       floor with an EMPTY list would mean a gate matching no patterns at all, reporting `pass`
    #       on everything: defect 11c re-entered through its own escape hatch. Caught by this very
    #       suite minutes after the escape was added. Replacing with nothing is never a legitimate
    #       ask — disabling the gate is what `enabled: false` is for, and that path is itself gated.
    repo = _make_repo(root / "replace_empty")
    cfgp = repo / ".claude" / "harness-gates.json"
    cfg = json.loads(cfgp.read_text())
    cfg["risk_patterns"] = []
    cfg["risk_patterns_replace"] = True
    cfgp.write_text(json.dumps(cfg))
    _commit_config(repo)
    (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", ".env")
    check("replace:true with an EMPTY list falls back to the defaults, it does not disarm", repo,
          ["commit", "-m", "add env"], False)


def _g_nopatterns(root: Path) -> None:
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


def _g_merge(root: Path) -> None:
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


def _g_missing(root: Path) -> None:
    # 12 — the wrapper must never brick the repo when the gate is missing (found in real use)
    repo = _make_repo(root / "missing")
    (repo / "scripts" / "harness-gates" / "commit_gate.py").unlink()
    (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", "-A")
    check("a MISSING gate script lets the commit through, never bricks the repo", repo,
          ["commit", "-m", "add env"], True)


def _g_disabled(root: Path) -> None:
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


def _g_watchdog(root: Path) -> None:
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


def _g_failopen(root: Path) -> None:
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


def _g_failclosed(root: Path) -> None:
    # 16 — fail_closed:true must still be available as an EXPLICIT opt-in.
    # This is the ONE case that needs the non-production posture, so it sets it itself rather than
    # every other fixture carrying it. Measured 2026-08-02: flipping _make_repo to production
    # (fail_closed: False) turned exactly this case red and nothing else.
    repo = _make_repo(root / "failclosed")
    cfgp = repo / ".claude" / "harness-gates.json"
    cfg = json.loads(cfgp.read_text()); cfg["fail_closed"] = True
    cfgp.write_text(json.dumps(cfg)); _commit_config(repo)
    gp = repo / "scripts" / "harness-gates" / "commit_gate.py"
    gp.write_text(gp.read_text().replace(
        "             forced: str | None = None) -> tuple[bool, str, str]:",
        "             forced: str | None = None) -> tuple[bool, str, str]:\n"
        "    raise RuntimeError('injected gate fault')"))
    (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", "-A")
    check("explicit fail_closed:true still blocks on gate error", repo,
          ["commit", "-m", "add env"], False)


def _g_overridelog(root: Path) -> None:
    # 17 — the override must be logged under its OWN verdict, or the "who watches the
    #      watchman" abuse counter can never fire (it was being logged as `pass`).
    repo = _make_repo(root / "overridelog")
    (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "add env [gate-ok: audited]")
    logtxt = (repo / "docs" / "status" / "verification-gate.log").read_text()
    _assert("an override is logged as `override`, so abuse stays countable",
            "\toverride\t" in logtxt, f"log was: {logtxt.strip()!r}")


def _g_noscanner(root: Path) -> None:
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


def _g_tripwire(root: Path) -> None:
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


def _g_execbit(root: Path) -> None:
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


def _g_mergedelta(root: Path) -> None:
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


def _g_mergeclean(root: Path) -> None:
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


def _g_mergenarrow(root: Path) -> None:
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


def _g_offswitch(root: Path) -> None:
    # 24 — M2: the off-switch must not be traceless. Editing the untracked worktree config to
    #      {"enabled": false} previously disabled the gate persistently with NO log line.
    repo = _make_repo(root / "offswitch")
    cfgp = repo / ".claude" / "harness-gates.json"
    cfg = json.loads(cfgp.read_text()); cfg["enabled"] = False
    cfgp.write_text(json.dumps(cfg))                       # on disk only — never committed
    (repo / ".env").write_text("SECRET=x\n"); _git(repo, "add", ".env")
    check("a WORKTREE-ONLY disable does not switch the gate off", repo,
          ["commit", "-m", "add env"], False)


def _g_offswitch2(root: Path) -> None:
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


def _g_repertoire(root: Path) -> None:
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


def _g_exampleverbatim(root: Path) -> None:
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
    rp = _fc_repo(root, "exampleverbatim")
    (rp / ".env").write_text("SECRET=x\n")
    _record(rp, "r.json", example); _git(rp, "add", "-A")
    check("the example VERBATIM is rejected (its date placeholder is unfilled)", rp,
          ["commit", "-m", "add env"], False)

    # The fixtures below carry a REGISTRY (via _fc_repo) so the example is judged under the same
    # rules this repo runs: an example whose failure_class is missing or dangling would sail
    # through a registry-less fixture and then block the first contributor who copied it.
    repo = _fc_repo(root, "exampledoc")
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
    # Each axis carries the SPECIFIC complaint it should provoke. A shared "did it block" oracle
    # cannot tell the intended rule from an implementation that crashed — under the fixtures'
    # fail_closed posture a crash blocks too — and it also cannot tell one axis's rule from
    # another's. Found by the independent review 2026-08-01: this loop was the one blocking group
    # still using the weak oracle after check_blocked_because was introduced for the rest, and it
    # stayed green under a mutant that replaced the failure-class check with a KeyError.
    example = example_filled
    for axis, mutate, needle in (
        ("date", lambda r: {**r, "date": "2020-01-01"}, "days old (max"),
        ("risk-path names", lambda r: {**r, "diff": "unrelated work", "files": []},
         "does not mention the risk-triggering file(s)"),
        ("evidence", lambda r: {**r, "evidence": ""}, '"evidence" is missing or empty'),
        ("checks", lambda r: {**r, "checks": []}, '"checks" must be a non-empty list'),
        # The fifth axis (2026-08-01): the example now ships a failure_class, so it is documented
        # schema and must be load-bearing here too — dropping it from example.json turns this red.
        ("failure class", lambda r: {k: v for k, v in r.items() if k != "failure_class"},
         '"failure_class" is missing'),
    ):
        rp = _fc_repo(root, f"exrot-{axis.split()[0]}")
        (rp / ".env").write_text("SECRET=x\n")
        (rp / "scripts" / "harness-gates" / "commit_gate.py").write_text(
            (rp / "scripts" / "harness-gates" / "commit_gate.py").read_text() + "\n# edit\n")
        _record(rp, "r.json", mutate(example)); _git(rp, "add", "-A")
        check_blocked_because(f"example with rotted {axis} is REJECTED", rp,
                              ["commit", "-m", "add env + gate edit"], needle)


# ------------------------------------------------------------------ #
# 24-27 — THE CROSS-PROJECT DEFECTS (2026-07-27, ported from the orchestration project's
# 2026-07-26 hardening; delivered via bus message seq 8 and re-fixed here at the source per
# the harness-ownership design note). Each was live in this tree until today; these cases keep them closed.
# ------------------------------------------------------------------ #


def _g_delrisk(root: Path) -> None:
    # 24 — DELETION. `--diff-filter=ACMR` dropped deletions ("a deleted file cannot carry a
    #      risk") — backwards: deleting an access-control file or a hook IS the risky edit, and a
    #      delete-only commit logged "nothing staged" and passed.
    repo = _make_repo(root / "delrisk")
    (repo / ".env").write_text("SECRET=x\n"); _record(repo, "r.json", _good_record())
    _git(repo, "add", "-A"); _git(repo, "commit", "-q", "-m", "seed [gate-ok: setup]")
    _git(repo, "rm", "-q", ".env")
    check("DELETING a risk file is gated (a deletion is a change)", repo,
          ["commit", "-m", "drop env"], False)


def _g_delcfg(root: Path) -> None:
    # 25 — SELF-DISABLE BY DELETION. The commit that removes the config must not be the one
    #      commit the gate cannot see. Judged under HEAD's rules (the ones in force).
    repo = _make_repo(root / "delcfg")
    _commit_config(repo)
    _git(repo, "rm", "-q", ".claude/harness-gates.json")
    check("DELETING the gate config is itself gated", repo,
          ["commit", "-m", "drop gate config"], False)


def _g_offcfg(root: Path) -> None:
    # 26 — SELF-DISABLE BY EDIT. Same hole through the front door: stage enabled:false.
    repo = _make_repo(root / "offcfg")
    _commit_config(repo)
    cfgp = repo / ".claude" / "harness-gates.json"
    cfg = json.loads(cfgp.read_text()); cfg["enabled"] = False
    cfgp.write_text(json.dumps(cfg)); _git(repo, "add", "-A")
    check("DISABLING the gate in a commit is itself gated (forced trigger)", repo,
          ["commit", "-m", "turn gate off"], False)


def _g_shims(root: Path) -> None:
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


def _g_shimkill(root: Path) -> None:
    # 27b — KNOWN LIMIT, asserted rather than hidden: REPLACING the shim with `exit 0` lands,
    #       because git runs hooks from the worktree — disarmed before it is asked. Closed one
    #       boundary out, at pre-push (push_gate.py, D30); this records the commit-side truth.
    repo = _make_repo(root / "shimkill")
    (repo / "scripts" / "git-hooks" / "commit-msg").write_text("#!/bin/sh\nexit 0\n")
    _git(repo, "add", "-A")
    check("KNOWN LIMIT: replacing the shim with `exit 0` disarms it for that same commit "
          "(caught at pre-push instead)", repo, ["commit", "-m", "sabotage shim"], True)


def _detector_repo(root: Path, name: str, extra: dict) -> Path:
    """A fixture repo whose only RISK pattern is auth.py, plus the given detector config.

    The risk list is deliberately narrowed so it does NOT overlap the detector paths: that is what
    makes "a detector triggers on its own" a real assertion rather than an accident of auth.py
    also matching. Same reason the real config declares scripts/secret-scan.sh, which matches no
    risk pattern in this repo either.
    """
    repo = _make_repo(root / name)
    cfgp = repo / ".claude" / "harness-gates.json"
    cfg = json.loads(cfgp.read_text())
    cfg["risk_patterns"] = [r"(^|/)auth\.py$"]
    cfg.update(extra)
    cfgp.write_text(json.dumps(cfg))
    _commit_config(repo)
    return repo


def _touch(repo: Path, rel: str) -> None:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("# detector edit\n")
    _git(repo, "add", "-A")


#: A complete, binding real_input block. Individual cases below break ONE field at a time.
_RI_OK = {"command": "python3 scripts/prompt-guard/real_shapes_test.py",
          "denominator": 14, "source": "the owner's real credential files (never printed)"}

_DET_CFG = {"detector_paths": ["scripts/prompt-guard/", "scripts/secret-scan.sh"],
            "detector_floor": 1}


def _g_detector(root: Path) -> None:
    """D10's mechanical half: a commit touching DETECTOR code must state a real-input denominator.

    WHY THESE CASES EXIST (the maintainer 2026-08-01, rank 19). Definition-of-Done item 10 requires an
    acceptance case using input the builder did not author. For a detector over natural input that
    is satisfiable by a corpus of size ZERO — measured here: real_shapes_test.py evaluated 0 real
    credentials and exited 0 while being named as validation evidence. So the record must carry a
    COUNT, and the count must clear a floor. Full reasoning: docs/design/why-tests-pass-but-tools-are-weak.md §5.
    """
    def rec(mentions: str, ri: dict | None) -> dict:
        body = {"diff": f"touches {mentions}", "checks": ["ran the detector against real input"],
                "evidence": "commit_gate_test.py", "date": date.today().isoformat()}
        if ri is not None:
            body["real_input"] = ri
        return body

    # 28 — the core obligation.
    repo = _detector_repo(root, "det_norec", _DET_CFG)
    _touch(repo, "scripts/prompt-guard/guard.py")
    _record(repo, "r.json", rec("guard.py", None))
    _git(repo, "add", "-A")
    check("detector code changed with NO real_input in the record is blocked", repo,
          ["commit", "-m", "tune the guard"], False)

    repo = _detector_repo(root, "det_ok", _DET_CFG)
    _touch(repo, "scripts/prompt-guard/guard.py")
    _record(repo, "r.json", rec("guard.py", _RI_OK))
    _git(repo, "add", "-A")
    check("detector code changed WITH a complete real_input lands", repo,
          ["commit", "-m", "tune the guard"], True)

    # 29 — the denominator has teeth, and a bool is not an int.
    repo = _detector_repo(root, "det_floor", _DET_CFG)
    _touch(repo, "scripts/prompt-guard/guard.py")
    _record(repo, "r.json", rec("guard.py", {**_RI_OK, "denominator": 0}))
    _git(repo, "add", "-A")
    check("a real_input denominator BELOW the floor is blocked (zero measured nothing)", repo,
          ["commit", "-m", "tune the guard"], False)

    repo = _detector_repo(root, "det_bool", _DET_CFG)
    _touch(repo, "scripts/prompt-guard/guard.py")
    _record(repo, "r.json", rec("guard.py", {**_RI_OK, "denominator": True}))
    _git(repo, "add", "-A")
    check("denominator=true is blocked (bool is an int in Python — the quiet way to fake a count)",
          repo, ["commit", "-m", "tune the guard"], False)

    # 30 — a detector path that matches NO risk pattern must still trigger, or a declared
    #      detector is a config that reads like coverage and is not.
    repo = _detector_repo(root, "det_norisk", _DET_CFG)
    _touch(repo, "scripts/secret-scan.sh")
    _record(repo, "r.json", rec("secret-scan.sh", None))
    _git(repo, "add", "-A")
    check("a detector path matching no RISK pattern still triggers the gate on its own", repo,
          ["commit", "-m", "tweak the scanner"], False)

    # 31 — floor 0 means "declared, not enforced": the count is still mandatory, only the
    #      minimum is lifted. A project may waive the floor; it may not waive the denominator.
    repo = _detector_repo(root, "det_floor0",
                          {"detector_paths": ["scripts/prompt-guard/"], "detector_floor": 0})
    _touch(repo, "scripts/prompt-guard/guard.py")
    _record(repo, "r.json", rec("guard.py", None))
    _git(repo, "add", "-A")
    check("detector_floor=0 still REQUIRES the real_input object", repo,
          ["commit", "-m", "tune the guard"], False)

    # 32 — an unreadable knob must fail toward the default, never toward disabled.
    repo = _detector_repo(root, "det_garbage",
                          {"detector_paths": ["scripts/prompt-guard/"], "detector_floor": "banana"})
    _touch(repo, "scripts/prompt-guard/guard.py")
    _record(repo, "r.json", rec("guard.py", {**_RI_OK, "denominator": 0}))
    _git(repo, "add", "-A")
    check("an unparseable detector_floor falls back to the default rather than disabling", repo,
          ["commit", "-m", "tune the guard"], False)

    # 33 — back-compat: a project that declares no detectors is unaffected. This is what keeps the
    #      mechanism declinable per the harness-ownership design note (values are the project's; the mechanism is ours).
    repo = _detector_repo(root, "det_absent", {})
    _touch(repo, "scripts/prompt-guard/guard.py")
    _record(repo, "r.json", rec("guard.py", None))
    _git(repo, "add", "-A")
    check("a project declaring NO detector_paths is not gated by this at all", repo,
          ["commit", "-m", "tune the guard"], True)


#: Sentinel for "this record has no failure_class KEY at all" — distinct from a key set to null,
#: which the gate reports differently and which `None` as a default would silently collapse into.
_MISSING = object()

#: A minimal registry: the gate only reads `entries[].id`, so two ids are enough to tell "cites a
#: real class" from "cites one that does not exist". Entry validation is check_failure_classes()'s
#: job (failure_classes_test.py), deliberately not duplicated here.
_FC_SEED = [{"id": "FC-001", "class": "a subsystem reports success while producing nothing"},
            {"id": "FC-002", "class": "a self-authored corpus measures the author's imagination"}]

FC_REL = "docs/harness/failure-classes.json"


def _write_registry(repo: Path, body) -> None:
    """Write the failure-class registry.

    `body` as a str lands verbatim (the corrupt-file cases); as BYTES it lands verbatim without
    any encoding step, which is the only way to build a registry that is not valid UTF-8 — the
    F-1 fixture. A list is wrapped as `{"entries": [...]}`.
    """
    p = repo / FC_REL
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(body, bytes):
        p.write_bytes(body)
    else:
        p.write_text(body if isinstance(body, str) else json.dumps({"entries": body}))


def _fc_repo(root: Path, name: str, body=_FC_SEED) -> Path:
    """A fixture repo whose HEAD already carries a registry — i.e. a project that adopted ADR 0014.

    Committing the registry into HEAD is what makes these cases real: the gate decides "is this
    project adopting?" from the file, not from a config key, and it compares the index against
    HEAD to see what an entry-adding commit ACTUALLY adds. A fixture that only wrote the file to
    disk would exercise neither half. `body=None` builds the opposite fixture — a project that
    never adopted — which must be unaffected.
    """
    repo = _make_repo(root / name)
    if body is not None:
        _write_registry(repo, body)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "seed the failure-class registry")
    return repo


def _g_failureclass(root: Path) -> None:
    """The forced write to the learning store: a gated record must DECLARE its failure class.

    WHY THESE CASES EXIST (the maintainer 2026-08-01, away-queue rank 30). Every write to the registry was
    optional, so it stopped: eight commits after 48ac48b, at least three of them fixing instances
    of this repo's flagship class, produced zero entries. The three accepted answers are an
    existing FC id (a RECURRENCE — the check existed and did not fire), {"new": "<sentence>"} whose
    entry lands in the SAME commit, and "none" (an explicit, greppable claim that nothing was
    fixed). Omission is not an answer. Full reasoning: verification_gate._failure_class_problems.
    """
    def rec(fc, mentions: str = ".env") -> dict:
        body = _good_record(mentions)
        if fc is not _MISSING:
            body["failure_class"] = fc
        return body

    # 34 — THE CORE OBLIGATION: a record that says nothing about failure classes does not bind.
    repo = _fc_repo(root, "fc_missing")
    (repo / ".env").write_text("SECRET=x\n"); _record(repo, "r.json", rec(_MISSING))
    _git(repo, "add", "-A")
    check_blocked_because("a record with NO failure_class is BLOCKED (omission is not an answer)",
                          repo, ["commit", "-m", "add env"], '"failure_class" is missing')

    repo = _fc_repo(root, "fc_recurrence")
    (repo / ".env").write_text("SECRET=x\n"); _record(repo, "r.json", rec("FC-001"))
    _git(repo, "add", "-A")
    check("a record citing an EXISTING FC id lands (a recurrence is the sharpest datum)", repo,
          ["commit", "-m", "add env"], True)

    repo = _fc_repo(root, "fc_none")
    (repo / ".env").write_text("SECRET=x\n"); _record(repo, "r.json", rec("none"))
    _git(repo, "add", "-A")
    check('"none" lands — an explicit assertion is auditable, silence never was', repo,
          ["commit", "-m", "add env"], True)

    # 35 — A CITATION MUST RESOLVE. A well-formed id pointing at nothing is the dangling
    #      reference of FC-005, in the file that exists because of FC-005.
    repo = _fc_repo(root, "fc_unknown")
    (repo / ".env").write_text("SECRET=x\n"); _record(repo, "r.json", rec("FC-777"))
    _git(repo, "add", "-A")
    check_blocked_because("an FC id that is in no registry entry is BLOCKED", repo,
                          ["commit", "-m", "add env"], "which is not an entry in")

    repo = _fc_repo(root, "fc_case")
    (repo / ".env").write_text("SECRET=x\n"); _record(repo, "r.json", rec("fc-001"))
    _git(repo, "add", "-A")
    check_blocked_because(
        "lowercase 'fc-001' is BLOCKED — recurrence counts match the registry's spelling", repo,
        ["commit", "-m", "add env"], "use the registry's own spelling FC-001")

    repo = _fc_repo(root, "fc_pad")
    (repo / ".env").write_text("SECRET=x\n"); _record(repo, "r.json", rec("  FC-002  "))
    _git(repo, "add", "-A")
    check("surrounding whitespace on an id is tolerated (not a reason to block a commit)", repo,
          ["commit", "-m", "add env"], True)

    # 36 — THE NON-STRING SHAPES. null is the quiet one: `rec.get()` cannot tell it from missing,
    #      so the check tests membership, and the message names it rather than saying "missing".
    # The three needles differ on purpose: null gets its own message (rec.get() cannot tell it from
    # missing, so the text must name it), while a list and a bool fall to the type complaint. A
    # single shared needle here would have passed against the wrong branch.
    for label, value, needle in (("null", None, '"failure_class" is null'),
                                 ("a list", ["FC-001"], "must be a string or an object, got list"),
                                 ("a bool", True, "must be a string or an object, got bool")):
        repo = _fc_repo(root, f"fc_shape_{label.split()[-1]}")
        (repo / ".env").write_text("SECRET=x\n"); _record(repo, "r.json", rec(value))
        _git(repo, "add", "-A")
        check_blocked_because(f"failure_class = {label} is BLOCKED", repo,
                              ["commit", "-m", "add env"], needle)

    # 37 — A NEW CLASS MUST ACTUALLY LAND. This is the whole forcing function: the sentence in the
    #      record is free prose, and prose is what stopped producing entries.
    repo = _fc_repo(root, "fc_new_nowrite")
    (repo / ".env").write_text("SECRET=x\n")
    _record(repo, "r.json", rec({"new": "a gate reads its own scope from the party it watches"}))
    _git(repo, "add", "-A")
    check_blocked_because('{"new": ...} with NO entry added to the registry is BLOCKED', repo,
                          ["commit", "-m", "add env"], "adds no entry to")

    repo = _fc_repo(root, "fc_new_ok")
    (repo / ".env").write_text("SECRET=x\n")
    _record(repo, "r.json", rec({"new": "a gate reads its own scope from the party it watches"}))
    _write_registry(repo, _FC_SEED + [{"id": "FC-003", "class": "a new one, landing here"}])
    _git(repo, "add", "-A")
    check('{"new": ...} lands when the entry is staged in the SAME commit', repo,
          ["commit", "-m", "add env"], True)

    # 38 — INDEX, NOT WORKTREE. Writing the entry to disk and not staging it is the same inversion
    #      the record itself is protected against (_g_inversion): the record would ship pointing at
    #      a class the committed registry does not contain.
    repo = _fc_repo(root, "fc_new_unstaged")
    (repo / ".env").write_text("SECRET=x\n")
    _record(repo, "r.json", rec({"new": "a gate reads its own scope from the party it watches"}))
    _git(repo, "add", ".env", "docs/status/verification/r.json")
    _write_registry(repo, _FC_SEED + [{"id": "FC-003", "class": "written to disk, never staged"}])
    check_blocked_because('{"new": ...} with the entry UNSTAGED is BLOCKED (the index is what lands)',
                          repo, ["commit", "-m", "add env"], "adds no entry to")

    # 39 — DECLINABILITY (the harness-ownership design note). A project that never adopted the registry has no way to
    #      satisfy an FC citation, so the mechanism must not manufacture a block there. The file
    #      IS the declaration — there is no config key to forget.
    repo = _fc_repo(root, "fc_absent", body=None)
    (repo / ".env").write_text("SECRET=x\n"); _record(repo, "r.json", rec(_MISSING))
    _git(repo, "add", "-A")
    check("a project with NO failure-class registry is not gated by this at all", repo,
          ["commit", "-m", "add env"], True)

    # 39b — but the commit that DELETES the registry does not get to be the exempt one.
    repo = _fc_repo(root, "fc_deleted")
    _git(repo, "rm", "-q", FC_REL)
    (repo / ".env").write_text("SECRET=x\n"); _record(repo, "r.json", rec(_MISSING))
    _git(repo, "add", "-A")
    check_blocked_because("DELETING the registry does not retire the field for that same commit",
                          repo, ["commit", "-m", "drop the registry"],
                          '"failure_class" is missing')

    # 40 — A BROKEN REGISTRY IS JUDGED PER CLAIM, not fail-open and not fail-closed-for-everything.
    #      A citation cannot be resolved against garbage, so it blocks; "none" consults the
    #      registry not at all, so blocking it would be an unrelated file locking up the commit.
    repo = _fc_repo(root, "fc_corrupt_cite", body="{not json at all")
    (repo / ".env").write_text("SECRET=x\n"); _record(repo, "r.json", rec("FC-001"))
    _git(repo, "add", "-A")
    check_blocked_because(
        "an FC citation against an UNREADABLE registry is BLOCKED (it cannot be resolved)",
        repo, ["commit", "-m", "add env"], "is not a readable registry")

    repo = _fc_repo(root, "fc_corrupt_none", body='{"entries": "not a list"}')
    (repo / ".env").write_text("SECRET=x\n"); _record(repo, "r.json", rec("none"))
    _git(repo, "add", "-A")
    check('"none" still lands against an unreadable registry (the claim consults nothing)', repo,
          ["commit", "-m", "add env"], True)

    # 41 — THE COVERAGE INTERACTION, caught before it shipped. The anti-rubber-stamp check is a
    #      substring test over the record; a free-prose class sentence mentioning a risk file would
    #      otherwise DISCHARGE coverage for it, quietly widening the one rule that makes a record
    #      non-transferable. Here the failure_class is itself valid (a new entry is staged), so the
    #      only thing that can block this commit is coverage.
    repo = _fc_repo(root, "fc_coverage")
    (repo / ".env").write_text("SECRET=x\n")
    _record(repo, "r.json", {"diff": "unrelated work", "checks": ["ran the suite"],
                             "evidence": "commit_gate_test.py", "date": date.today().isoformat(),
                             "failure_class": {"new": "the .env loader trusted its own output"}})
    _write_registry(repo, _FC_SEED + [{"id": "FC-003", "class": "the loader trusted its output"}])
    _git(repo, "add", "-A")
    check_blocked_because("a risk file named ONLY inside the class sentence does not satisfy coverage",
                          repo, ["commit", "-m", "add env"],
                          "does not mention the risk-triggering file(s)")

    # 41b — AN ARBITRARY STRING. The suite tested FC-777 (dangling), fc-001 (case), "none", null,
    #       list, bool and the dict shapes — and never a plain wrong word. Independent review
    #       2026-08-02 (hardening case): deleting the free-string rejection made "banana", "FC-1", "FC-0001"
    #       and "" all legal, and every suite stayed green.
    for bad in ("banana", "FC-1", "FC-0001", ""):
        repo = _fc_repo(root, f"fc_free_{bad or 'empty'}")
        (repo / ".env").write_text("SECRET=x\n"); _record(repo, "r.json", rec(bad))
        _git(repo, "add", "-A")
        check_blocked_because(f"failure_class = {bad!r} is BLOCKED", repo,
                              ["commit", "-m", "add env"], 'neither an FC-NNN id nor "none"')

    # 41c — THE DISCLOSURE ITSELF. When a project has no registry the requirement is INACTIVE, and
    #       the gate says so in the log so a pass with the check off is not byte-identical to a
    #       real pass. Independent review 2026-08-02 (hardening case): deleting the note left every suite
    #       green, and the session watchdog then counts the phrase — so both halves are asserted
    #       here, together, because they are one mechanism with two ends.
    repo = _fc_repo(root, "fc_note", body=None)
    (repo / ".env").write_text("SECRET=x\n"); _record(repo, "r.json", rec("none"))
    _git(repo, "add", "-A")
    check("a project with no registry still lands", repo, ["commit", "-m", "add env"], True)
    log = (repo / "docs" / "status" / "verification-gate.log")
    _assert("the log SAYS the failure-class check was inactive (not silently absent)",
            log.is_file() and "failure-class check INACTIVE" in log.read_text(),
            "the pass line is indistinguishable from a real pass")
    _assert("the session watchdog COUNTS that note",
            "failure-class check inactive: 1" in subprocess.run(
                [sys.executable, "-c",
                 "import sys; sys.path.insert(0, %r); import session_gate as s;"
                 "from pathlib import Path; print(s._gate_health(Path('.')))" % str(HERE)],
                cwd=repo, text=True, capture_output=True).stdout,
            "the note is grep-only — nothing surfaces it to a human")

    # 42 — A REGISTRY THAT IS NOT VALID UTF-8 (independent review 2026-08-01, F-1). `git show`
    #      exits 0 and Python's decode blows up; the first version funnelled that into "the file is
    #      not there", so BOTH snapshots read as absent, adoption went False, and the whole
    #      requirement switched off while logging an ordinary `pass`. Identical in shape to this
    #      repo's own registered class — the publication tripwire that skipped non-UTF8 files so ten
    #      .pyc build paths read as CLEAN. Unreadable must mean unreadable, never absent.
    _FC_BAD_BYTES = b'{"entries": [{"id":"FC-001","class":"\xff\xfe not utf-8"}]}'

    repo = _fc_repo(root, "fc_nonutf8_missing", body=_FC_BAD_BYTES)
    (repo / ".env").write_text("SECRET=x\n"); _record(repo, "r.json", rec(_MISSING))
    _git(repo, "add", "-A")
    check_blocked_because("a NON-UTF8 registry does not switch the requirement off", repo,
                          ["commit", "-m", "add env"], '"failure_class" is missing')

    repo = _fc_repo(root, "fc_nonutf8_cite", body=_FC_BAD_BYTES)
    (repo / ".env").write_text("SECRET=x\n"); _record(repo, "r.json", rec("FC-777"))
    _git(repo, "add", "-A")
    check_blocked_because("an FC citation against a NON-UTF8 registry is BLOCKED", repo,
                          ["commit", "-m", "add env"], "is not a readable registry")

    repo = _fc_repo(root, "fc_nonutf8_none", body=_FC_BAD_BYTES)
    (repo / ".env").write_text("SECRET=x\n"); _record(repo, "r.json", rec("none"))
    _git(repo, "add", "-A")
    check('"none" still lands against a NON-UTF8 registry (it consults nothing)', repo,
          ["commit", "-m", "add env"], True)

    # 43 — A `//` DOC COMMENT IS NOT A CLAIM ABOUT THIS DIFF (independent review 2026-08-01, F-5).
    #      The shipped example record carries a `//failure_class` comment naming the registry, and
    #      everyone who copies the example carries it too. Here the record's ONLY mention of the
    #      risk file sits in such a comment, so coverage must not be discharged.
    repo = _fc_repo(root, "fc_comment_coverage")
    (repo / ".env").write_text("SECRET=x\n")
    _record(repo, "r.json", {"diff": "unrelated work", "checks": ["ran the suite"],
                             "evidence": "commit_gate_test.py", "date": date.today().isoformat(),
                             "//note": "for example, a change to .env would be named here",
                             "failure_class": "none"})
    _git(repo, "add", "-A")
    check_blocked_because("a risk file named ONLY inside a // doc comment does not satisfy coverage",
                          repo, ["commit", "-m", "add env"],
                          "does not mention the risk-triggering file(s)")


def _g_expectation(root: Path) -> None:
    """ENFORCED `expectation` — a risk record must say what it PREDICTS (the maintainer 2026-08-02).

    WHY THESE CASES EXIST AND WHY THEY LOOK LIKE THIS. When the field was switched on, every suite
    stayed green — because no fixture carries scripts/learning/loop.py, so no fixture had adopted
    the loop and the new rule could not fire in any of them. An enforcement with no case that can
    go red is FC-004 wearing a green tick. So each fixture here ADOPTS explicitly, and the
    non-adopting case is kept as the control that proves adoption is what switches it on.
    """
    def rec(exp, fc="none") -> dict:
        body = _good_record(".env")
        body["failure_class"] = fc
        if exp is not _MISSING:
            body["expectation"] = exp
        return body

    def adopt(repo: Path) -> None:
        (repo / "scripts" / "learning").mkdir(parents=True, exist_ok=True)
        (repo / "scripts" / "learning" / "loop.py").write_text("# the loop\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "adopt the learning loop [gate-ok: bootstrap]")

    repo = _fc_repo(root, "exp_missing"); adopt(repo)
    (repo / ".env").write_text("SECRET=x\n"); _record(repo, "r.json", rec(_MISSING))
    _git(repo, "add", "-A")
    check_blocked_because("a record with NO expectation is BLOCKED once the loop is adopted",
                          repo, ["commit", "-m", "add env"], '"expectation" is missing')

    repo = _fc_repo(root, "exp_ok"); adopt(repo)
    (repo / ".env").write_text("SECRET=x\n")
    _record(repo, "r.json", rec("the loader stops trusting its own output once this lands"))
    _git(repo, "add", "-A")
    check("a record WITH a falsifiable expectation lands", repo, ["commit", "-m", "add env"], True)

    repo = _fc_repo(root, "exp_thin"); adopt(repo)
    (repo / ".env").write_text("SECRET=x\n"); _record(repo, "r.json", rec("it works"))
    _git(repo, "add", "-A")
    check_blocked_because("a placeholder expectation is BLOCKED (same 12-char floor as loop.py)",
                          repo, ["commit", "-m", "add env"], '"expectation" says nothing')

    for label, value in (("null", None), ("a list", ["x"])):
        repo = _fc_repo(root, f"exp_shape_{label.split()[-1]}"); adopt(repo)
        (repo / ".env").write_text("SECRET=x\n"); _record(repo, "r.json", rec(value))
        _git(repo, "add", "-A")
        check_blocked_because(f"expectation = {label} is BLOCKED", repo,
                              ["commit", "-m", "add env"],
                              '"expectation" is missing' if value is None
                              else '"expectation" says nothing')

    repo = _fc_repo(root, "exp_zwsp"); adopt(repo)
    (repo / ".env").write_text("SECRET=x\n")
    # L1 (independent review 2026-08-03): twelve U+200B ZERO WIDTH SPACEs cleared the floor at the
    # gate AND at the store, because both counted code points. verification_gate.expectation_chars
    # counts PRINTABLE non-whitespace characters, and scripts/learning/loop.py imports it — one
    # counter, so the gate and the store cannot disagree about what "says something" means.
    _record(repo, "r.json", rec("​" * 40))
    _git(repo, "add", "-A")
    check_blocked_because("an expectation of 40 ZERO WIDTH SPACEs is BLOCKED (L1)",
                          repo, ["commit", "-m", "add env"], '"expectation" says nothing')

    # THE COVERAGE INTERACTION, and it is case 41's exact twin one field over (independent review
    # 2026-08-03, M2). `expectation` is mandatory free prose the author writes about the change, so
    # a prediction sentence that happens to name a risk file would DISCHARGE coverage for it —
    # re-opening the transferability hole that case 41 closed for `failure_class`, in the same
    # round that added the field. Here the expectation is itself valid, so the ONLY thing that can
    # block this commit is coverage.
    repo = _fc_repo(root, "exp_coverage"); adopt(repo)
    (repo / ".env").write_text("SECRET=x\n")
    _record(repo, "r.json", {
        "diff": "unrelated work", "checks": ["ran the suite"],
        "evidence": "commit_gate_test.py", "date": date.today().isoformat(),
        "failure_class": "none",
        "expectation": "after this change the .env loader stops trusting its own output"})
    _git(repo, "add", "-A")
    check_blocked_because(
        "a risk file named ONLY inside the EXPECTATION does not satisfy coverage",
        repo, ["commit", "-m", "add env"], "does not mention the risk-triggering file(s)")

    # THE CONTROL. A project that never adopted the loop must be untouched by this — the file IS
    # the declaration, so there is no config key to forget and no way to be half-adopted.
    repo = _fc_repo(root, "exp_notadopted")
    (repo / ".env").write_text("SECRET=x\n"); _record(repo, "r.json", rec(_MISSING))
    _git(repo, "add", "-A")
    check("a project without scripts/learning/loop.py is not gated by this at all", repo,
          ["commit", "-m", "add env"], True)


#: The groups, in REPORT order. Each builds its own fixture repo, so they are independent of one
#: another; the tuple's order is what makes the printed report byte-identical to a sequential run.
GROUPS = (
    _g_clean,
    _g_norec,
    _g_bound,
    _g_stamp,
    _g_stale,
    _g_noev,
    _g_override,
    _g_inversion,
    _g_recordpath,
    _g_dasha,
    _g_pathspec,
    _g_alias,
    _g_comment,
    _g_heredocish,
    _g_neighbourflag,
    _g_nopatterns,
    _g_widen,
    _g_badpattern,
    _g_replace_empty,
    _g_merge,
    _g_missing,
    _g_disabled,
    _g_watchdog,
    _g_failopen,
    _g_failclosed,
    _g_overridelog,
    _g_noscanner,
    _g_tripwire,
    _g_execbit,
    _g_mergedelta,
    _g_mergeclean,
    _g_mergenarrow,
    _g_offswitch,
    _g_offswitch2,
    _g_repertoire,
    _g_exampleverbatim,
    _g_delrisk,
    _g_delcfg,
    _g_offcfg,
    _g_shims,
    _g_shimkill,
    _g_detector,
    _g_failureclass,
    _g_expectation,
)


def main() -> int:
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        # One results list PER GROUP, filled by that group's own thread (see _CURRENT), so the
        # report can be rebuilt in DEFINITION order rather than in completion order.
        buckets: list[list[tuple[str, bool, str]]] = [[] for _ in GROUPS]

        def _run(idx: int) -> None:
            _CURRENT.results = buckets[idx]
            try:
                GROUPS[idx](root)
            except Exception as exc:                      # noqa: BLE001 — see below
                # A group that dies must COST a case, never quietly remove one: silently losing
                # rows would shrink the total and read as "fewer tests", which is the failure
                # mode this whole suite exists to make impossible.
                _assert(f"{GROUPS[idx].__name__} — GROUP CRASHED", False, repr(exc))
            finally:
                _CURRENT.results = None

        # Subprocess-bound work (git + python children), so threads are the right pool and the
        # worker count is about how many child processes to keep in flight, not about the GIL.
        workers = min(16, (os.cpu_count() or 4))
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(_run, range(len(GROUPS))))

        for bucket in buckets:
            RESULTS.extend(bucket)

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
