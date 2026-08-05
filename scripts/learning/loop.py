#!/usr/bin/env python3
"""
loop.py — the harness learning loop's event stream: record a prediction, resolve it later, count.

WHAT THIS IS FOR
    Track A — one pass over one piece of work:
        observation -> decision -> EXPECTATION -> what actually happened -> verdict
    A log of decisions can always be narrated into "that went fine." A log of PREDICTIONS cannot.
    This file stores the predictions and their resolutions, so the record can contradict its author.

WHY A DATABASE AND NOT MORE JSON (a decision by the maintainer, 2026-08-02)
    Everything else in this harness is flat files, and two of the three failures that decision was
    taken to avoid have already happened here:
      * docs/status/traces/*.jsonl holds 262 rows with NO field distinguishing a real row from a
        test fixture, which is why the Phase-5 retro is parked (ADR 0012 amendment 1). A CHECK
        constraint refuses those rows at write time; a JSON file cannot.
      * scripts/qas/run_suites.py needed a whole-run flock because an overlapping writer could
        snapshot a half-written file and persist the corruption. SQLite gives atomicity for free.
    `sqlite3` is in the standard library, so this adds no dependency, nothing to install, and
    nothing for the `ask` list to gate.

    WHAT GIT STILL OWNS, and this is the half a database is bad at: history, review and recovery.
    `export` writes the whole stream to a git-tracked JSONL snapshot; `import_` rebuilds the
    database from it. The .db is DERIVED and git-ignored. If it is lost, restore it from the
    snapshot. If a row looks wrong, git history says when it changed.

ENFORCED — the field this stores is REQUIRED
    `expectation` is mandatory on a risk-triggering verification record wherever this project has
    adopted the loop (the maintainer switched it on 2026-08-02; verification_gate._one_record_problems).
    Adoption is the PRESENCE of this file, so a project that has not copied scripts/learning/ is
    not gated. This module itself still blocks nothing — it records, and the gate reads what it
    records. An earlier version of this paragraph said the field was "not yet required by any
    gate"; that was true for about an hour and then false, and a primary source that lies about
    whether a control is live is worse than no comment (independent review 2026-08-02, F15).

ONE ROOT, ONE STORE — no path may be overridden on its own (ruled by the maintainer, 2026-08-04, rank 41)
    Every file this layer reads or writes hangs off a single `Store(root)`: the database, the
    snapshot, the failure-class registry, the strategy cards. There is NO `--db` flag and no
    module-level path constant that a function can fall back to.

    WHY, AND IT IS NOT HYPOTHETICAL (independent review 2026-08-03, C2 — reproduced twice, in
    SHIPPED code, with no mutation needed). `--db <throwaway>` overrode the database and nothing
    else, so `resolve` and `export` wrote the OVERRIDDEN database over the DEFAULT snapshot:
    `loop.py --db /tmp/x export` took the git-tracked stream from 8 rows to 0 in one command. The
    identical defect had been found and fixed in `harvest` weeks earlier — the fix was applied to
    that one function and its three siblings were left alone. Parameterising each write site is
    what produced the finding; deriving every path from one argument DELETES the class, because an
    overridden root cannot name a file inside the real repo at all.

GOTCHAS
    * Counters are a VIEW, never a table. If a count and the stream disagree, the stream wins —
      there is deliberately no second place to be wrong (the plan's storage rule).
    * `origin` is NOT decorative. Tests and fixtures MUST write origin='test'. `report` counts only
      origin='real'. This is the one field the trace stream lacked, and its absence is what made a
      majority-fixture corpus look like evidence.
    * An expectation must be falsifiable. The store can only enforce non-emptiness and a minimum
      length; "expect: it works" passes and defeats the purpose. `report` surfaces the
      never-resolved count precisely so that theatre is visible as a number.

RUN
    python3 scripts/learning/loop.py record --kind commit --subject verification_gate.py \
        --decision "..." --expect "..."
    python3 scripts/learning/loop.py resolve 3 --contradicted --outcome "..." --class FC-023
    python3 scripts/learning/loop.py open | report | export | import
    (--root <dir> points the WHOLE store at another tree; the tests use it, nothing else does.)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import subprocess
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent

# THE EXPECTATION FLOOR LIVES IN THE GATE, and this module imports it rather than repeating the
# number. The gate DEMANDS an expectation; this store KEEPS it, and a record the gate accepted but
# the store refused is a prediction that vanished in the seam between them. There used to be a
# hand-copied `12` here and a `length(trim(expectation)) >= 12` SQLite CHECK; twelve U+200B
# characters satisfied both (independent review 2026-08-03, L1), and fixing that in two places is
# how this repo's flagship defect class starts. A hard ImportError is deliberate: a loop that
# guesses its own floor is worse than a loop that will not start.
sys.path.insert(0, str(HERE.parent / "harness-gates"))
from verification_gate import (  # noqa: E402
    EXPECTATION_MIN_CHARS, expectation_chars, is_record_path,
)


def _repo_root_from_cwd() -> Path:
    """The git repo the CALLER is standing in, falling back to this file's own repo.

    The post-commit hook runs with cwd at the repo root, so this resolves to the same tree the
    commit landed in. The fallback keeps `loop.py report` working from anywhere inside a checkout
    that git cannot be asked about.
    """
    try:
        out = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, timeout=8)
        if out.returncode == 0 and out.stdout.strip():
            return Path(out.stdout.strip()).resolve()
    except Exception:
        pass
    return HERE.parent.parent

#: Kinds of decision the loop tracks. A brief IS a decision — that is the whole reason the briefing
#: research and the memory loop turned out to be one mechanism rather than two.
KINDS = ("commit", "brief", "design", "review", "research")

#: Resolutions. `unchecked` is the ABSENCE of a row value (NULL), never a stored string — a
#: prediction nobody went back to is a real state and must not be confused with a judged one.
RESOLUTIONS = ("held", "contradicted")

SCHEMA = """
CREATE TABLE IF NOT EXISTS expectation (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    created      TEXT    NOT NULL,
    origin       TEXT    NOT NULL DEFAULT 'real',
    kind         TEXT    NOT NULL,
    subject      TEXT    NOT NULL,
    decision     TEXT    NOT NULL,
    expectation  TEXT    NOT NULL,
    source       TEXT    NOT NULL,
    outcome      TEXT,
    resolution   TEXT,
    resolved     TEXT,
    failure_class TEXT,
    strategy     TEXT,
    CHECK (origin IN ('real','test')),
    CHECK (kind IN ('commit','brief','design','review','research')),
    CHECK (resolution IS NULL OR resolution IN ('held','contradicted')),
    -- A prediction has to say something. The LENGTH half of this rule moved to Python
    -- (_check_expectation) because SQLite's length() counts CODE POINTS, so twelve U+200B ZERO
    -- WIDTH SPACEs satisfied `length(trim(expectation)) >= 12` while rendering as nothing at all
    -- (independent review 2026-08-03, L1). SQL has no unicode-category function, so the rule
    -- cannot be expressed here without a second, weaker definition of "says something" — and the
    -- gate and the store disagreeing about that is the exact seam this store exists to close.
    -- What SQLite still guarantees is non-emptiness, which no code path can bypass.
    CHECK (length(trim(expectation)) > 0),
    CHECK (length(trim(decision))    >= 3),
    -- A resolution without an outcome is a verdict with no evidence behind it.
    CHECK (resolution IS NULL OR (outcome IS NOT NULL AND length(trim(outcome)) > 0)),
    -- Only a contradiction may name a failure class: classes record what went WRONG.
    CHECK (failure_class IS NULL OR resolution = 'contradicted')
);

-- COUNTERS ARE DERIVED. Never a table. See the module docstring's gotchas.
CREATE VIEW IF NOT EXISTS class_recurrence AS
    SELECT failure_class AS id, COUNT(*) AS contradicted
      FROM expectation
     WHERE origin = 'real' AND failure_class IS NOT NULL
     GROUP BY failure_class;

CREATE VIEW IF NOT EXISTS subject_health AS
    SELECT subject,
           SUM(resolution = 'held')         AS held,
           SUM(resolution = 'contradicted') AS contradicted,
           SUM(resolution IS NULL)          AS unchecked
      FROM expectation
     WHERE origin = 'real'
     GROUP BY subject;
"""

#: A strategy slug becomes a FILENAME (curate.add_strategy writes docs/strategies/<slug>.md), so it
#: is validated at every point it can enter the store — not just where a card is created.
#: Independent review 2026-08-02, F4, REPRODUCED: `add_strategy` validated kebab-case but `resolve`
#: and `import_` did not, so two contradicted rows carrying "../../SECURITY" plus one file-moving
#: command relocated a file out of the repository. (That command — `curate.py quarantine --apply` —
#: was itself deleted on 2026-08-04 when the loop's periphery was parked, which removes THAT
#: instance and not the class: `stream.jsonl` is git-tracked and `import_` inserts it verbatim, so
#: a corrupted snapshot is still a delivery path into every future writer.) curate.add_strategy
#: calls THIS function rather than carrying its own regex — one shape, three doors.
SLUG_RE = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")


def _check_slug(slug):
    if slug is not None and not SLUG_RE.fullmatch(str(slug)):
        raise ValueError(f"strategy slug must be kebab-case, got {slug!r} — it becomes a filename")


def _check_expectation(text) -> None:
    """Refuse a prediction that says nothing. ONE definition, shared with the gate.

    Counted in printable non-whitespace characters by verification_gate.expectation_chars, which
    is the same function verification_gate._one_record_problems uses to decide whether a commit may
    land. The two MUST agree: a record the gate demanded and the store refused is a prediction that
    disappeared between being required and being kept.

    This is a Python-side check because the rule is not expressible in SQL — see the SCHEMA comment.
    It is applied at every door into the store: `record` (the API), and `import_` (the git-tracked
    snapshot, which is an untrusted input — a corrupted snapshot is a delivery path, exactly as it
    was for strategy slugs).
    """
    if not isinstance(text, str) or expectation_chars(text) < EXPECTATION_MIN_CHARS:
        n = expectation_chars(text) if isinstance(text, str) else 0
        raise ValueError(
            f"expectation must carry at least {EXPECTATION_MIN_CHARS} printable non-whitespace "
            f"characters, got {n} — a prediction that renders as nothing cannot be contradicted")


COLUMNS = ("id", "created", "origin", "kind", "subject", "decision", "expectation",
           "source", "outcome", "resolution", "resolved", "failure_class", "strategy")


class Store:
    """Every path the learning layer reads or writes, derived from ONE root. See the ONE ROOT note.

    The four paths are not independently settable, and that is the entire design: `db` and
    `snapshot` are two representations of the same stream, so a caller able to move one without the
    other can write a throwaway database over the real repo's tracked snapshot — which is exactly
    what `--db` did (round-5 C2). `classes` and `strategies` hang off the same root because
    scripts/learning/curate.py writes them and had the identical latent shape (round-5 M6): real
    repo paths as module constants, survivable in the suite only by monkeypatching.

    The connection is owned here and opened lazily, so no function can be handed a connection from
    one root and a file path from another.

    GOTCHA: SQLite does not honour some pragmas unless told to, and a silently-unconstrained
    database is exactly the failure this store exists to avoid — the connection is configured
    before any caller can write to it.
    """

    def __init__(self, root: Path | str | None = None) -> None:
        self.root = Path(root).resolve() if root is not None else _repo_root_from_cwd()
        self.dir = self.root / "docs" / "status" / "learning"
        self.db = self.dir / "loop.db"
        self.snapshot = self.dir / "stream.jsonl"
        self.classes = self.root / "docs" / "harness" / "failure-classes.json"
        self.strategies = self.root / "docs" / "strategies"
        self._con: sqlite3.Connection | None = None

    @property
    def con(self) -> sqlite3.Connection:
        if self._con is None:
            self._con = self._open()
        return self._con

    def _open(self) -> sqlite3.Connection:
        self.dir.mkdir(parents=True, exist_ok=True)
        fresh = not self.db.exists()
        con = sqlite3.connect(self.db)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        con.executescript(SCHEMA)
        self._con = con
        # THE DATABASE IS DERIVED; THE SNAPSHOT IS THE TRUTH (independent review 2026-08-02, F6).
        # The .db is git-ignored, so EVERY fresh clone starts without one — and the first
        # record-bearing commit would then export a one-row database over the tracked snapshot,
        # destroying the stream and restarting ids at 1 (so `resolve <id>` would address a
        # different prediction). `import_` existed and nothing ever called it. Rebuilding here, and
        # ONLY when the database is genuinely empty, makes the round trip real instead of
        # theoretical. It used to be guarded on "the caller did not override --db"; with one root
        # there is nothing to guard — a temp store rebuilds from ITS OWN snapshot or from nothing.
        if fresh and self.snapshot.is_file():
            try:
                if not con.execute("SELECT 1 FROM expectation LIMIT 1").fetchone():
                    import_(self)
            except Exception:
                pass
        return con

    def close(self) -> None:
        if self._con is not None:
            self._con.close()
            self._con = None

    def __repr__(self) -> str:                                   # pragma: no cover - diagnostics
        return f"Store(root={self.root})"


def record(store: Store, *, kind: str, subject: str, decision: str, expectation: str,
           source: str = "orchestrator", origin: str = "real") -> int:
    """Write one prediction. Returns its id, which is what a later `resolve` refers to."""
    _check_expectation(expectation)
    cur = store.con.execute(
        "INSERT INTO expectation (created, origin, kind, subject, decision, expectation, source)"
        " VALUES (?,?,?,?,?,?,?)",
        (date.today().isoformat(), origin, kind, subject, decision, expectation, source))
    store.con.commit()
    return int(cur.lastrowid)


def resolve(store: Store, rid: int, *, outcome: str, resolution: str,
            failure_class: str | None = None, strategy: str | None = None) -> None:
    """Close a prediction with what actually happened.

    Re-resolving is refused rather than silently overwritten: a prediction that has already been
    judged, then quietly re-judged, is how a contradicted expectation becomes a held one.

    Raises LookupError / ValueError — NOT SystemExit. A library function that exits the process
    cannot be tested for its refusals without taking the test runner down with it, and it took the
    runner down with it once: the first mutation run of loop_test.py aborted mid-suite and printed
    a shorter all-green report instead of a failure. Exiting is the CLI's job, at the bottom.
    """
    _check_slug(strategy)
    con = store.con
    row = con.execute("SELECT resolution FROM expectation WHERE id = ?", (rid,)).fetchone()
    if row is None:
        raise LookupError(f"no expectation with id {rid}")
    if row["resolution"] is not None:
        raise ValueError(f"expectation {rid} is already resolved as {row['resolution']!r} — "
                         "record a NEW expectation rather than rewriting a judged one")
    con.execute(
        "UPDATE expectation SET outcome=?, resolution=?, resolved=?, failure_class=?, strategy=?"
        " WHERE id = ?",
        (outcome, resolution, date.today().isoformat(), failure_class, strategy, rid))
    con.commit()


def open_rows(store: Store) -> list[sqlite3.Row]:
    """Predictions nobody has gone back to. The primary thing the watcher chases."""
    return store.con.execute(
        "SELECT * FROM expectation WHERE resolution IS NULL AND origin='real' ORDER BY created, id"
    ).fetchall()


def report(store: Store) -> dict:
    """The digest the watcher reads — small on purpose.

    A model reading this sees a few hundred tokens of counts, never the stream itself. Feeding a
    model the whole store is the front-loading mistake that makes memory perform WORSE than no
    memory (EvoMemBench, 128K), and it is the thing progressive disclosure exists to prevent.
    """
    con = store.con
    q = lambda s: con.execute(s).fetchone()[0]                              # noqa: E731
    total = q("SELECT COUNT(*) FROM expectation WHERE origin='real'")
    resolved = q("SELECT COUNT(*) FROM expectation WHERE origin='real' AND resolution IS NOT NULL")
    held = q("SELECT COUNT(*) FROM expectation WHERE origin='real' AND resolution='held'")
    contra = q("SELECT COUNT(*) FROM expectation WHERE origin='real' AND resolution='contradicted'")
    return {
        "total": total,
        "resolved": resolved,
        "unchecked": total - resolved,
        "held": held,
        "contradicted": contra,
        # THE THEATRE METRIC. If predictions are written and never resolved, the field is a box
        # being ticked and the loop is measuring nothing. Stated as a number so it cannot hide.
        "never_resolved_pct": round(100 * (total - resolved) / total, 1) if total else 0.0,
        "recurrence": {r["id"]: r["contradicted"]
                       for r in con.execute("SELECT * FROM class_recurrence ORDER BY 2 DESC")},
        # away-queue rank 38: enforcement is due at ~20 resolutions.
        "enforcement_due": resolved >= 20,
    }


def export(store: Store) -> int:
    """Write the whole stream to the store's git-tracked JSONL snapshot. Returns rows written.

    This is the half SQLite is bad at. The .db is derived and git-ignored; THAT file is the
    durable, reviewable, recoverable copy. Sorted by id so the diff is stable and a review shows
    only what actually changed.

    TAKES NO PATH, ON PURPOSE. The destination is `store.snapshot`, which was derived from the same
    root as `store.db` — so the database being read and the file being written are provably two
    views of one stream. The version with a `path=None` default is the one that emptied the real
    repo's tracked snapshot from a throwaway database (round-5 C2): every caller that forgot the
    argument silently addressed production.
    """
    store.dir.mkdir(parents=True, exist_ok=True)
    rows = store.con.execute(f"SELECT {','.join(COLUMNS)} FROM expectation ORDER BY id").fetchall()
    with store.snapshot.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps({k: r[k] for k in COLUMNS}, ensure_ascii=False) + "\n")
    return len(rows)


def import_(store: Store) -> int:
    """Rebuild the database from the store's snapshot. Returns rows loaded.

    The round trip is the point: it is what makes the git copy a real backup rather than a
    write-only archive nobody has ever restored from. loop_test.py exercises it.

    THE SNAPSHOT IS AN UNTRUSTED INPUT. It is a git-tracked text file that anything can edit, and
    this function inserts it verbatim — so it validates the same two fields `record` does. A
    hostile `strategy` slug in the snapshot was an arbitrary-file-move primitive (independent
    review 2026-08-02, F4, reproduced); an unprintable `expectation` is the same door for L1.
    """
    if not store.snapshot.is_file():
        return 0
    con = store.con
    con.execute("DELETE FROM expectation")
    n = 0
    for line in store.snapshot.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        _check_slug(d.get("strategy"))
        _check_expectation(d.get("expectation"))
        con.execute(
            f"INSERT INTO expectation ({','.join(COLUMNS)}) "
            f"VALUES ({','.join('?' * len(COLUMNS))})", tuple(d.get(k) for k in COLUMNS))
        n += 1
    con.commit()
    return n


#: Where the commit gate keeps verification records. Kept in step with the gate's default; a project
#: that moves `verification_dir` in .claude/harness-gates.json will need this to follow.
VERIFICATION_REL = "docs/status/verification"


def _harvest_key(path: str, expectation: str) -> str:
    """The idempotency key for one harvested prediction: record PATH + hash of the PREDICTION.

    AMEND-STABLE, which the old key was not (independent review 2026-08-03, M3). The key used to
    be the commit's short sha plus the record filename, and `git commit --amend` mints a NEW sha
    for the same work — so post-commit re-ran, the dedupe query missed, and the same prediction was
    banked twice. That is not cosmetic: every count the watcher reports is over this table, so a
    duplicate inflates `never_resolved_pct` (the theatre metric) and pulls the rank-38
    `enforcement_due` trigger early. A store whose own numbers move when you fix a typo in a commit
    message is not measuring the thing it claims to.

    Path + expectation text is the pair that identifies the prediction itself rather than the
    commit that happened to carry it. Rewording the prediction is a DIFFERENT prediction and
    correctly banks again.
    """
    return f"{path}@{hashlib.sha256(expectation.strip().encode('utf-8')).hexdigest()[:12]}"


def harvest(store: Store, repo: Path | None = None, ref: str = "HEAD",
            origin: str = "real") -> list[int]:
    """Pull `expectation` out of the verification record(s) in a commit. Returns new row ids.

    THE POINT OF THIS FUNCTION, and it is the whole reason the loop might survive: nothing else here
    happens unless somebody REMEMBERS to type a command, and a store fed by memory stops being fed —
    that is away-queue rank 30's finding, and this file would have reproduced it exactly. The
    post-commit hook calls this, so an expectation written into a record is banked whether or not
    anyone thinks about it afterwards.

    `repo` is the git tree to READ commits from and defaults to the store's own root. It is a
    separate argument only because the suite harvests from a throwaway repo into a throwaway
    store; production passes neither and gets one root for both. NOTHING is written outside
    `store` — the snapshot is `store.snapshot`, because `export` no longer takes a path at all.
    The earlier shape of this function took an explicit `snapshot=` argument, and its three
    siblings did not: `loop.py --db <throwaway> export` still wrote the real repo's tracked stream
    (round-5 C2). Parameterising one writer is not a fix; deriving every path from one root is.

    IDEMPOTENT by `_harvest_key` (record path + hash of the prediction) — post-commit can run more
    than once for one commit (amend, hook re-run), and a duplicated prediction would inflate every
    count the watcher reports.

    NEVER RAISES to its caller in the hook path — post-commit must not disturb a commit that has
    already happened. Errors here mean one unbanked expectation, which `watch.py` will show as a
    record with no row; a hook that fails loudly on a completed commit is the worse trade.
    """
    repo = Path(repo) if repo is not None else store.root
    con = store.con
    out: list[int] = []
    try:
        sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "--short=10", ref],
                             capture_output=True, text=True, timeout=8).stdout.strip()
        # -z / NUL split: `.split()` on whitespace silently SKIPPED any record whose filename
        # contains a space, and a harvest that quietly drops a prediction is the whole disease.
        names = [n for n in subprocess.run(
            ["git", "-C", str(repo), "show", "--name-only", "--format=", "-z", ref],
            capture_output=True, text=True, timeout=8).stdout.split("\0") if n]
    except Exception:
        return out
    for path in names:
        # The SAME record-path predicate the three gates use (verification_gate.is_record_path) —
        # a harvest that disagreed with the gate about what a record is would bank predictions the
        # gate never demanded, or miss ones it did.
        if not is_record_path(path, VERIFICATION_REL):
            continue
        try:
            blob = subprocess.run(["git", "-C", str(repo), "show", f"{ref}:{path}"],
                                  capture_output=True, text=True, timeout=8)
            rec = json.loads(blob.stdout) if blob.returncode == 0 else None
        except Exception:
            continue
        if not isinstance(rec, dict):
            continue
        exp = rec.get("expectation")
        if not isinstance(exp, str) or expectation_chars(exp) < EXPECTATION_MIN_CHARS:
            continue
        subject = _harvest_key(path, exp)
        # The LEGACY key is checked too, so switching to the amend-stable key does not re-bank
        # every prediction already in the stream. Delete this second query once no row written
        # before 2026-08-04 remains (they are visible as subjects containing a space).
        legacy = f"{sha} {Path(path).name}"
        if con.execute("SELECT 1 FROM expectation WHERE kind='commit' AND subject IN (?,?)",
                       (subject, legacy)).fetchone():
            continue
        diff = rec.get("diff")
        # F11: `record` can RAISE — `decision` comes from the record's own `diff`, and a diff
        # shorter than the CHECK floor throws IntegrityError on a path whose docstring promised it
        # never raises. A short diff must degrade to the placeholder, not take the hook down.
        dec = diff.strip() if isinstance(diff, str) and len(diff.strip()) >= 3 else "(no diff)"
        try:
            out.append(record(store, kind="commit", subject=subject, decision=dec,
                              expectation=exp.strip(), source="post-commit", origin=origin))
        except Exception:
            continue
    if out:
        export(store)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Learning-loop event stream (observe mode)")
    # --root, NEVER --db. `--db` moved the database and left the snapshot pointing at the real
    # repo, so a throwaway run overwrote the tracked stream (round-5 C2, reproduced in shipped
    # code). One root means an override CANNOT name a file inside the real repo; the invariant is
    # locked by loop_test's "every CLI command against a temp root leaves git status clean".
    ap.add_argument("--root", default=None,
                    help="point the WHOLE store (db, snapshot, registries) at another tree; "
                         "default: the git repo of the current directory. Tests use this.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("record", help="write a prediction")
    r.add_argument("--kind", required=True, choices=KINDS)
    r.add_argument("--subject", required=True)
    r.add_argument("--decision", required=True)
    r.add_argument("--expect", required=True, dest="expectation")
    r.add_argument("--source", default="orchestrator")
    r.add_argument("--origin", default="real", choices=("real", "test"))

    v = sub.add_parser("resolve", help="close a prediction with what happened")
    v.add_argument("id", type=int)
    v.add_argument("--outcome", required=True)
    g = v.add_mutually_exclusive_group(required=True)
    g.add_argument("--held", action="store_true")
    g.add_argument("--contradicted", action="store_true")
    v.add_argument("--class", dest="failure_class", default=None)
    v.add_argument("--strategy", default=None)

    h = sub.add_parser("harvest", help="bank the expectation from a commit's verification record")
    h.add_argument("--ref", default="HEAD")

    sub.add_parser("open", help="predictions nobody has resolved")
    sub.add_parser("report", help="the digest the watcher reads")
    sub.add_parser("export", help="write the git-tracked snapshot")
    sub.add_parser("import", help="rebuild the database from the snapshot")

    a = ap.parse_args()
    store = Store(a.root)
    rel = store.snapshot.relative_to(store.root)

    try:
        if a.cmd == "record":
            rid = record(store, kind=a.kind, subject=a.subject, decision=a.decision,
                         expectation=a.expectation, source=a.source, origin=a.origin)
            print(f"recorded expectation {rid}")
        elif a.cmd == "resolve":
            resolve(store, a.id, outcome=a.outcome,
                    resolution="held" if a.held else "contradicted",
                    failure_class=a.failure_class, strategy=a.strategy)
            print(f"resolved {a.id} as {'held' if a.held else 'contradicted'}")
            export(store)
        elif a.cmd == "harvest":
            ids = harvest(store, ref=a.ref)
            print(f"banked {len(ids)} expectation(s) from {a.ref}" if ids
                  else f"no new expectation in {a.ref}")
        elif a.cmd == "open":
            rows = open_rows(store)
            if not rows:
                print("no open expectations")
            for r in rows:
                print(f"  {r['id']:>4}  {r['created']}  {r['kind']:<8} {r['subject']}\n"
                      f"        expected: {r['expectation']}")
        elif a.cmd == "report":
            print(json.dumps(report(store), indent=2))
        elif a.cmd == "export":
            print(f"exported {export(store)} row(s) to {rel}")
        elif a.cmd == "import":
            print(f"loaded {import_(store)} row(s) from {rel}")
    except (LookupError, ValueError) as exc:
        # EXITING IS THE CLI'S JOB, and it is done in ONE place. The library raises; a library
        # function that called sys.exit took the test runner down with it once and printed a
        # shorter all-green report (see resolve's docstring). `record` gained the same class of
        # refusal when the expectation floor moved to Python, so the handler moved out here rather
        # than being copied onto a second branch.
        print(f"⛔ {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
