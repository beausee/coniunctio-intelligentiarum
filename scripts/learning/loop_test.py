#!/usr/bin/env python3
"""
loop_test.py — cases for the learning-loop event stream.

WHAT THIS SUITE IS ACTUALLY FOR. The maintainer chose SQLite over more JSON for ONE reason: a store
refuses bad rows at write time and a JSON file cannot. So the load-bearing cases here are the
NEGATIVE ones — the writes that must be rejected. A suite that only proved "we can insert a row"
would pass just as happily against a schema with every CHECK deleted, which is FC-004 (a test that
passes under both the correct and the broken implementation).

Every case therefore either (a) asserts a write is REFUSED, or (b) asserts a number the stream
computes. Each runs against a throwaway Store in a temp dir; nothing touches the real
docs/status/learning/.

THE TWO CASES THAT GUARD THE REPO'S OWN DATA — read these before editing anything here.

  1. "the suite NEVER writes the repo's tracked stream". Round 5 (2026-08-03, finding C1) proved
     the previous version of this case COULD NOT FAIL: it read its "before" bytes AFTER five
     harvests had already run, and its final harvest produced no rows, so `if out: export(...)` —
     the exact line it claimed to guard — never executed. With the fix reverted the suite printed
     PASS 36/36 while deleting 6 of the 7 rows of docs/status/learning/stream.jsonl, including the
     row asserting that this protection exists.
     The rewritten case therefore does three things the old one did not:
       * takes the baseline as the FIRST statement of the run, before any Store exists;
       * ASSERTS that a harvest banked rows, so the guarded export path is proven to have executed;
       * re-hashes at the very end, after every other case has run.
     An assertion whose subject never executes is not a weaker test. It is a test that reports
     safety it does not provide, which is worse than no test at all.

  2. "no CLI command against a temp root can touch the repo's learning files". This is the
     invariant that replaced round-5 C2: `--db <throwaway>` moved the database and left the
     snapshot aimed at the real repo, so `export` and `resolve` wrote a throwaway store over the
     tracked stream in SHIPPED code, with no mutation needed. There is no `--db` any more, and this
     case runs EVERY subcommand against a temp root and then measures the whole of
     docs/status/learning/ — the directory, not the one file somebody remembered, because the
     defect was about a path being DERIVABLE. `_learning_state` explains why that measurement is a
     BEFORE/AFTER DELTA (git's view plus content hashes) rather than "is git status empty?": the
     first legitimate `loop.py resolve` on the real store turned the empty-status version red for a
     reason that had nothing to do with the suite, and a false red is how a case gets deleted.
     The run-level half of it lives in main(), for the same reason case 1 does.

RUN:  python3 scripts/learning/loop_test.py      (exit 0 = all pass)
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))
import loop  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []

#: How many cases a complete run reports. A crash partway through would otherwise SHRINK the total
#: and print a smaller all-green summary, which reads as success — found while mutation-testing this
#: very file (stripping the CHECKs aborted the run instead of failing a case). Same class as the
#: group-crash rule in commit_gate_test/push_gate_test: a suite must never quietly lose coverage.
#: ASYMMETRIC ON PURPOSE — a FLOOR, not an equality (away-queue rank 45, 2026-08-05). It used to be
#: `== EXPECTED_CASES`, so ADDING two cases printed "60/60 passed" and then exited 1 with
#: "coverage SHRANK — expected 58". A shrink detector that also fires on growth puts the maintenance
#: cost on the honest path, and the lesson it teaches is "raise the number until it stops
#: complaining" — which is how the floor eventually stops meaning anything. Growth is silent now;
#: only a real shrink fails, and a run that grows past the floor SAYS SO and asks for the bump so
#: the floor keeps rising with the suite rather than drifting behind it.
#: Same shape as away-queue rank 25 one layer up, where the validation-set watch had to be
#: asymmetric for the same reason. Teeth: loop_test's own final block, mutation-proven both ways.
MINIMUM_CASES = 62       # 60 + the two asymmetry cases added by rank 45 itself

#: The repo's own tracked stream. Read ONLY — hashed at the start of the run and again at the end.
REAL_STREAM = REPO / "docs" / "status" / "learning" / "stream.jsonl"



def coverage_verdict(ran: int, floor: int) -> tuple[bool, str]:
    """(is_the_run_complete, the line to print) for a run that reported `ran` cases.

    A PURE FUNCTION so the asymmetry itself is testable. The rule it encodes is the whole of
    away-queue rank 45: BELOW the floor is a failure and says SHRANK; ABOVE it is honest work,
    passes, and asks for the floor to be raised; exactly at it is silent.
    """
    if ran < floor:
        return False, f"  ⛔ ran {ran} case(s), floor is {floor} — coverage SHRANK"
    if ran > floor:
        return True, (f"  ↑ {ran} case(s) — above the floor of {floor}. "
                      f"Raise MINIMUM_CASES to {ran} in the same commit that added them.")
    return True, ""


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), "" if ok else detail))


def refuses(name: str, fn) -> None:
    """Assert a write is REFUSED. The negative cases are the point of the suite."""
    try:
        fn()
        check(name, False, "the write SUCCEEDED — the constraint is missing or was dropped")
    except (sqlite3.IntegrityError, sqlite3.DatabaseError, ValueError, LookupError):
        check(name, True)


def good(store, **kw) -> int:
    base = dict(kind="commit", subject="verification_gate.py",
                decision="scope the push-gate exemption to the parent tree",
                expectation="no legacy commit is blocked and no post-rule commit is exempt",
                origin="test")
    base.update(kw)
    return loop.record(store, **base)


def _stream_bytes() -> bytes | None:
    return REAL_STREAM.read_bytes() if REAL_STREAM.is_file() else None


def main() -> int:
    # BASELINE FIRST — before a Store is constructed, before any harvest, before anything at all.
    # Round-5 C1 was precisely a baseline taken too late (see the module docstring). TWO baselines,
    # because the run-level one is the only place either can be positioned correctly: a case that
    # takes its own baseline mid-run can only measure what happens after it, and the whole point of
    # C1 is that the damage had already been done by then.
    # RANK 45 — the coverage tripwire's own asymmetry, proven in both directions. Placed before
    # the run so a crash in _cases() cannot remove them from the count they are about.
    check("coverage: REMOVING a case fails loudly",
          coverage_verdict(MINIMUM_CASES - 1, MINIMUM_CASES) == (
              False, f"  ⛔ ran {MINIMUM_CASES - 1} case(s), floor is {MINIMUM_CASES} — "
                     f"coverage SHRANK"),
          f"got {coverage_verdict(MINIMUM_CASES - 1, MINIMUM_CASES)!r}")
    check("coverage: ADDING a case passes, and asks for the floor to be raised",
          coverage_verdict(MINIMUM_CASES + 1, MINIMUM_CASES)[0]
          and "SHRANK" not in coverage_verdict(MINIMUM_CASES + 1, MINIMUM_CASES)[1]
          and "Raise MINIMUM_CASES" in coverage_verdict(MINIMUM_CASES + 1, MINIMUM_CASES)[1],
          f"got {coverage_verdict(MINIMUM_CASES + 1, MINIMUM_CASES)!r}")

    before_real = _stream_bytes()
    before_dir = _learning_state()

    try:
        _cases()
    except Exception as exc:                      # noqa: BLE001 — see MINIMUM_CASES
        # A crash must COST a case, never remove one. Without this an exception mid-run prints a
        # shorter all-green report, which is indistinguishable from a clean pass.
        check("SUITE CRASHED before completing", False, repr(exc))

    # ...and the final word of the run, after every case has had its chance to write.
    check("the suite NEVER writes the repo's tracked stream", _stream_bytes() == before_real,
          f"{REAL_STREAM} changed during the test run")
    after_dir = _learning_state()
    check("...nor ANY other file under docs/status/learning/", after_dir == before_dir,
          f"before={before_dir}\n        after={after_dir}")

    ok = sum(1 for _, o, _ in RESULTS if o)
    for name, o, detail in RESULTS:
        print(f"  {'PASS' if o else 'FAIL'}  {name}" + (f"\n        {detail}" if detail else ""))
    print("-" * 62)
    complete, coverage_line = coverage_verdict(len(RESULTS), MINIMUM_CASES)
    if coverage_line:
        print(coverage_line)
    print(f"  {ok}/{len(RESULTS)} passed")
    return 0 if (ok == len(RESULTS) and complete) else 1


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args],
                          capture_output=True, text=True, timeout=20).stdout


def _learning_state() -> tuple[str, dict[str, str]]:
    """(git's view of docs/status/learning/, sha256 of every file currently in it).

    A DELTA, NOT A STATE. The first version of the C2 invariant case asserted that
    `git status --porcelain docs/status/learning/` was EMPTY, which conflates "this run wrote the
    directory" with "somebody has an uncommitted change there" — and the first legitimate
    `loop.py resolve` on the real store turned the suite red for a reason that had nothing to do
    with the suite. A false red is not the safe direction: it is how a case gets deleted.

    Both halves are needed, and they cover different blind spots. Porcelain sees a file APPEARING
    or being DELETED; it does NOT see an already-modified file being modified further (it reads
    " M path" before and after), which is exactly the state this suite now runs in. The content
    hashes close that. Same reasoning as run_suites.py's worktree-integrity check, one scale down.
    """
    d = REPO / "docs" / "status" / "learning"
    porcelain = _git(REPO, "status", "--porcelain", "docs/status/learning/")
    digest = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
              for p in sorted(d.glob("*")) if p.is_file()} if d.is_dir() else {}
    return porcelain, digest


def _cases() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        store = loop.Store(tmp / "store")

        # ---- the happy path exists, so the negatives below mean something -----------------
        rid = good(store)
        check("a well-formed expectation is recorded", isinstance(rid, int) and rid > 0)
        con = store.con

        # ---- CONSTRAINTS: the entire reason for choosing a store that refuses -------------
        refuses("an EMPTY expectation is refused", lambda: good(store, expectation="   "))
        refuses("a trivial expectation ('it works') is refused as too short",
                lambda: good(store, expectation="it works"))
        # L1 (independent review 2026-08-03): twelve U+200B ZERO WIDTH SPACEs cleared both the gate
        # and the SQLite CHECK, because both counted code points. Both now count PRINTABLE
        # non-whitespace characters, via one function (verification_gate.expectation_chars).
        refuses("an expectation of 12 ZERO WIDTH SPACEs is refused (L1)",
                lambda: good(store, expectation="​" * 12))
        refuses("an expectation padded with non-breaking spaces is refused (L1, generalised)",
                lambda: good(store, expectation=" " * 20 + "ok"))
        refuses("an empty decision is refused", lambda: good(store, decision=""))
        refuses("an unknown kind is refused", lambda: good(store, kind="vibes"))
        refuses("an unknown origin is refused", lambda: good(store, origin="fixture"))
        refuses("a resolution with NO outcome is refused (a verdict needs evidence)",
                lambda: con.execute(
                    "UPDATE expectation SET resolution='held' WHERE id=?", (rid,)))
        refuses("an invalid resolution word is refused",
                lambda: con.execute(
                    "UPDATE expectation SET resolution='mostly', outcome='x' WHERE id=?", (rid,)))
        refuses("a failure_class on a HELD expectation is refused",
                lambda: con.execute(
                    "UPDATE expectation SET resolution='held', outcome='fine',"
                    " failure_class='FC-001' WHERE id=?", (rid,)))

        # ---- resolution behaviour --------------------------------------------------------
        loop.resolve(store, rid, outcome="a feature branch inherited the exemption for its whole life",
                     resolution="contradicted", failure_class="FC-023")
        row = con.execute("SELECT * FROM expectation WHERE id=?", (rid,)).fetchone()
        check("resolving stores outcome, resolution and date",
              row["resolution"] == "contradicted" and row["outcome"] and row["resolved"])

        # A judged prediction must not be quietly re-judged — that is how a contradiction becomes
        # a success and the whole record stops being able to contradict its author.
        try:
            loop.resolve(store, rid, outcome="actually fine", resolution="held")
            check("re-resolving a judged expectation is refused", False, "it was overwritten")
        except ValueError:
            check("re-resolving a judged expectation is refused", True)

        # ---- ORIGIN: the field the trace stream lacked -----------------------------------
        # 262 rows over three days with no way to tell a real row from a fixture is why the
        # Phase-5 retro is parked. `report` must count only real rows.
        rep = loop.report(store)
        check("test rows are EXCLUDED from the report (the ADR 0012 defect)",
              rep["total"] == 0, f"report counted test rows: {rep}")

        r_real = loop.record(store, kind="brief", subject="round-1 review brief",
                             decision="brief the reviewer on the failure_class change",
                             expectation="the reviewer will open every consumer of the record",
                             origin="real")
        loop.resolve(store, r_real, outcome="it never opened push_gate.py",
                     resolution="contradicted", failure_class="FC-023")
        rep = loop.report(store)
        check("a real row IS counted", rep["total"] == 1 and rep["contradicted"] == 1, str(rep))
        check("recurrence counts real contradictions per class",
              rep["recurrence"].get("FC-023") == 1, str(rep["recurrence"]))

        # ---- the theatre metric ----------------------------------------------------------
        loop.record(store, kind="design", subject="watcher", decision="report only, change nothing",
                    expectation="the watcher never mutates a store it reads", origin="real")
        rep = loop.report(store)
        check("unchecked predictions are visible as a percentage",
              rep["unchecked"] == 1 and rep["never_resolved_pct"] == 50.0, str(rep))

        # THE origin='real' RULE LIVES AT FOUR SITES, and it is locked at all four (independent
        # review 2026-08-03, M5 / mutations M28+M30: "one origin='real' rule at three sites, locked
        # at one"). `report` was covered; `open_rows`, `class_recurrence` and `subject_health` were
        # not, so deleting the filter from any of them left the suite green while a fixture row
        # entered the numbers the watcher reports. An UNRESOLVED TEST ROW is what makes the
        # open_rows case able to fail at all — without one, a filter-free query returns the same
        # count and the assertion is vacuous.
        loop.record(store, kind="review", subject="a fixture nobody resolved",
                    decision="prove the origin filter is load-bearing here too",
                    expectation="an unresolved fixture row never appears in open()", origin="test")
        check("open() lists exactly the unresolved REAL rows, not test rows",
              len(loop.open_rows(store)) == 1,
              str([dict(r) for r in loop.open_rows(store)]))
        health = {r["subject"] for r in con.execute("SELECT * FROM subject_health").fetchall()}
        check("subject_health excludes test rows (the origin rule at its fourth site)",
              "a fixture nobody resolved" not in health and "verification_gate.py" not in health,
              str(sorted(health)))

        # ---- counters are DERIVED, never a second truth ----------------------------------
        # If a counter could be written independently it could disagree with the stream. Proving
        # it is a VIEW is proving there is no second place to be wrong.
        for view in ("class_recurrence", "subject_health"):
            kind = con.execute(
                "SELECT type FROM sqlite_master WHERE name=?", (view,)).fetchone()["type"]
            check(f"{view} is a VIEW, not a table", kind == "view", f"it is a {kind}")

        # ---- the git round trip ----------------------------------------------------------
        # A backup nobody has restored from is not a backup. Export, wipe, re-import, compare.
        # Both halves now address store.snapshot; there is no path argument to get wrong.
        n = loop.export(store)
        check("export writes to the store's OWN snapshot, inside its own root",
              store.snapshot.is_file() and store.root in store.snapshot.parents)
        before = con.execute("SELECT * FROM expectation ORDER BY id").fetchall()
        loaded = loop.import_(store)
        after = con.execute("SELECT * FROM expectation ORDER BY id").fetchall()
        # EVERY row, real and test alike — the snapshot is the durable copy of the whole stream,
        # not of the subset `report` counts. Compared against the table's own count rather than a
        # literal, so adding a case above cannot silently turn this into "export wrote SOME rows".
        check("export writes every row", n == len(before) and n > 0, f"wrote {n} of {len(before)}")
        check("import restores the stream byte-for-byte",
              loaded == n and [tuple(r) for r in before] == [tuple(r) for r in after])

        # ---- SLUG VALIDATION: a strategy slug becomes a FILENAME --------------------------
        # curate.add_strategy writes docs/strategies/<slug>.md, so an unvalidated slug is an
        # arbitrary-file-write primitive — reproduced by the independent review: two contradicted
        # rows carrying "../../SECURITY" plus one apply moved a file out of the repository.
        # add_strategy validated; resolve() and import_() did not. Every door needs the case, or
        # the next fix removes the guard and nothing goes red (which is what happened here first).
        for bad in ("../../SECURITY", "/etc/passwd", "Bad-Slug", "a/b", "x..y"):
            sid = good(store)
            refuses(f"resolve() refuses slug {bad!r} (it becomes a filename)",
                    lambda b=bad, i=sid: loop.resolve(
                        store, i, outcome="o", resolution="held", strategy=b))
        sid = good(store)
        loop.resolve(store, sid, outcome="o", resolution="held", strategy="good-card")
        check("a kebab-case slug is accepted",
              con.execute("SELECT strategy FROM expectation WHERE id=?", (sid,)).fetchone()[0]
              == "good-card")

        # The snapshot is a git-tracked TEXT file, so it is an untrusted input to import_.
        hostile = loop.Store(tmp / "hostile")
        hostile.dir.mkdir(parents=True, exist_ok=True)
        base_row = {"id": 1, "created": "2026-08-02", "origin": "real", "kind": "review",
                    "subject": "s", "decision": "ddd",
                    "expectation": "a long enough prediction here", "source": "x", "outcome": "o",
                    "resolution": "held", "resolved": "2026-08-02", "failure_class": None,
                    "strategy": None}
        hostile.snapshot.write_text(
            json.dumps({**base_row, "strategy": "../../SECURITY"}) + "\n", encoding="utf-8")
        refuses("import_() refuses a hostile slug from the git-tracked snapshot",
                lambda: loop.import_(hostile))
        hostile.snapshot.write_text(
            json.dumps({**base_row, "expectation": "​" * 40}) + "\n", encoding="utf-8")
        refuses("import_() refuses an unprintable expectation from the snapshot (L1)",
                lambda: loop.import_(hostile))
        hostile.close()

        # ---- HARVEST: the loop must fill without anyone remembering ----------------------
        # This is the case that decides whether the whole design survives contact with a real week.
        # Everything else in this file works only if somebody types a command; a store fed by memory
        # stops being fed (away-queue rank 30). harvest() is called by post-commit, so these cases
        # run a REAL git repo and a REAL commit.
        repo = tmp / "harvest-repo"
        (repo / "docs" / "status" / "verification").mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.email", "t@t.t"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True)

        def commit_record(name, body, amend=False):
            (repo / "docs/status/verification" / name).write_text(json.dumps(body))
            subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
            cmd = ["git", "commit", "-q", "-m", name] + (["--amend"] if amend else [])
            subprocess.run(cmd, cwd=repo, check=True, capture_output=True)

        hstore = loop.Store(tmp / "harvest-store")
        commit_record("a.json", {"diff": "touched the gate",
                                 "expectation": "the exemption binds every post-rule commit"})
        ids = loop.harvest(hstore, repo=repo, origin="test")
        # THE GUARDED EXPORT PATH MUST HAVE RUN. `harvest` only exports `if out:`, and round-5 C1
        # was a regression case whose final harvest returned [] — so the line it claimed to guard
        # never executed and the case could not fail. Asserting a non-empty result is what makes
        # the "never writes the real stream" case at the end of main() mean something.
        check("harvest banks an expectation written into a verification record", len(ids) == 1)
        check("...and the guarded export path RAN, writing the store's own snapshot",
              hstore.snapshot.is_file() and hstore.snapshot.read_text().strip() != "")
        row = hstore.con.execute("SELECT * FROM expectation WHERE id=?", (ids[0],)).fetchone()
        check("the harvested row is attributed to the hook, not to a person",
              row["source"] == "post-commit" and row["kind"] == "commit")

        check("harvest is IDEMPOTENT — re-running banks nothing",
              loop.harvest(hstore, repo=repo, origin="test") == [])

        # M3: `git commit --amend` mints a NEW sha for the SAME prediction. The old key was
        # (short sha + filename), so an amend re-banked the row and inflated every count the
        # watcher reports. The key is now (record path + hash of the prediction text).
        commit_record("a.json", {"diff": "touched the gate, reworded",
                                 "expectation": "the exemption binds every post-rule commit"},
                      amend=True)
        check("harvest is idempotent under `git commit --amend` (M3)",
              loop.harvest(hstore, repo=repo, origin="test") == [])
        check("...and the amend did NOT duplicate the row",
              hstore.con.execute("SELECT COUNT(*) FROM expectation "
                                 "WHERE source='post-commit'").fetchone()[0] == 1)
        # ...but a genuinely DIFFERENT prediction in the same file still banks.
        commit_record("a.json", {"diff": "touched the gate again",
                                 "expectation": "the push boundary now resolves detector hits too"})
        check("a REWORDED prediction is a new prediction and IS banked",
              len(loop.harvest(hstore, repo=repo, origin="test")) == 1)

        commit_record("b.json", {"diff": "no prediction here"})
        check("a record with NO expectation is skipped, not invented",
              loop.harvest(hstore, repo=repo, origin="test") == [])

        commit_record("c.json", {"diff": "x", "expectation": "it works"})
        check("a trivial expectation is NOT banked (same floor as the schema)",
              loop.harvest(hstore, repo=repo, origin="test") == [])

        commit_record("d.json", {"diff": "x", "expectation": "​" * 30})
        check("an unprintable expectation is NOT banked (same counter as the gate, L1)",
              loop.harvest(hstore, repo=repo, origin="test") == [])

        # THE RECORD-PATH FILTER, at the FOURTH site (round 6: one shape, four sites). harvest()
        # calls the shared verification_gate.is_record_path; these cases prove it is CALLED. A
        # harvest that disagreed with the gate about what a record IS would bank predictions from
        # files the gate never demanded one from — every count watch.py reports, and every
        # contradiction loop.py resolves, would then be about a corpus the gate never saw.
        # Each body carries a DISTINCT expectation, so idempotency cannot mask a false pass.
        def commit_file(rel, body):
            p = repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(body))
            subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-q", "-m", rel], cwd=repo, check=True,
                           capture_output=True)

        commit_file("package.json", {"diff": "x", "expectation":
                                     "a prediction outside the verification dir is not harvested"})
        check("a record-shaped file OUTSIDE the verification dir is NOT harvested",
              loop.harvest(hstore, repo=repo, origin="test") == [])

        commit_file("docs/status/verification/notes.txt",
                    {"diff": "x", "expectation":
                     "a prediction in a non-json file is not harvested either"})
        check("a record-shaped file INSIDE the dir but not .json is NOT harvested",
              loop.harvest(hstore, repo=repo, origin="test") == [])

        check("harvest never raises on a non-repo path",
              loop.harvest(hstore, repo=tmp / "nope", origin="test") == [])

        # ...and a harvested test row must not be labelled real.
        check("harvest stamps the origin it is given, not always 'real'",
              hstore.con.execute("SELECT COUNT(*) FROM expectation WHERE source='post-commit' "
                                 "AND origin='real'").fetchone()[0] == 0)
        hstore.close()

        # ---- THE C2 INVARIANT: an overridden root cannot reach the real repo --------------
        # Every CLI subcommand, against a temp root, and then ONE question to git. `--db` used to
        # move only the database, so `export`/`resolve` wrote the real repo's tracked snapshot from
        # a throwaway store — in shipped code, no mutation needed (round-5 C2). There is no --db;
        # this proves the replacement holds for every command rather than for the ones remembered.
        cli_root = tmp / "cli-root"
        cli_root.mkdir()
        loop_py = str(HERE / "loop.py")
        learning_before = _learning_state()

        def cli(*args) -> subprocess.CompletedProcess:
            return subprocess.run([sys.executable, loop_py, "--root", str(cli_root), *args],
                                  capture_output=True, text=True, timeout=60, cwd=str(REPO))

        rc_record = cli("record", "--kind", "design", "--subject", "cli",
                        "--decision", "prove the root holds", "--origin", "test",
                        "--expect", "no command can address the real repo's learning files")
        for sub in (["report"], ["open"], ["export"], ["import"], ["harvest"],
                    ["resolve", "1", "--held", "--outcome", "it held"]):
            r = cli(*sub)
            check(f"CLI `{sub[0]}` against a temp root exits cleanly", r.returncode == 0,
                  f"rc={r.returncode} {r.stderr.strip()[:200]}")
        check("CLI `record` against a temp root exits cleanly", rc_record.returncode == 0,
              rc_record.stderr.strip()[:200])
        check("...and the temp root is where the writes actually landed",
              (cli_root / "docs/status/learning/stream.jsonl").is_file()
              and (cli_root / "docs/status/learning/loop.db").is_file())
        # THE WHOLE DIRECTORY, before and after: the defect was a path being DERIVABLE, so the
        # check cannot be a hash of the one file somebody remembered. See _learning_state for why
        # it is a delta and why git's view alone is not enough.
        learning_after = _learning_state()
        check("no CLI command against a temp root touched docs/status/learning/",
              learning_after == learning_before,
              f"before={learning_before} after={learning_after}")
        check("the `--db` flag is GONE (it is the C2 defect, not a feature)",
              cli("--db", "/tmp/x", "report").returncode != 0)

        # ---- enforcement trigger (away-queue rank 38) ------------------------------------
        check("enforcement is NOT yet due at 2 resolutions",
              loop.report(store)["enforcement_due"] is False)
        for i in range(20):
            x = loop.record(store, kind="commit", subject=f"s{i}", decision="ddd",
                            expectation="a prediction long enough to pass the check", origin="real")
            loop.resolve(store, x, outcome="ok", resolution="held")
        check("enforcement becomes due at 20 resolutions (rank 38 trigger)",
              loop.report(store)["enforcement_due"] is True)
        store.close()


if __name__ == "__main__":
    sys.exit(main())
