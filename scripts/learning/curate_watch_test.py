#!/usr/bin/env python3
"""
curate_watch_test.py — cases for the Curator and the Watcher.

WHAT MATTERS HERE. Two properties carry the whole design, and both are the kind that fail silently:

  1. THE CURATOR NEVER REWRITES. ACE measured a store losing 18,282 tokens of knowledge to a single
     model-driven rewrite. Our defence is that the curator appends and nothing else — so the load-
     bearing case asserts that EXISTING ENTRIES ARE BYTE-IDENTICAL after a write.
  2. THE WATCHER NEVER WRITES. A watcher that can touch what it measures is measuring itself. The
     case for that hashes every file it can reach, before and after a run.

A suite that only checked "the tool produced output" would pass against a curator that rewrote the
registry and a watcher that edited the stream. Those two cases are why this file exists.

THE WATCHED SET IS WIDER THAN IT WAS (independent review 2026-08-03, M4). It used to hash the
failure-class registry, the review trial and the temp database — and NOT the stream snapshot or
docs/strategies/. Two mutations survived that gap: the watcher could rewrite the tracked stream and
this case stayed green. It now hashes both, for the TEMP root the watcher is pointed at AND for the
real repo, because those catch different bugs: the temp set catches a watcher that writes what it
reads, and the real set catches a watcher that still holds a module constant pointing at production.

NO MONKEYPATCHING (round-5 M6). The previous version swapped `curate.CLASSES`/`curate.STRATEGIES`
for temp paths mid-run, which is a test working around a defect rather than a test of a fixed
design: real repo paths as module constants is the same shape as the `--db` override that emptied
the tracked snapshot. Every path now comes from `loop.Store(root)`, so a temp root is simply a
temp root.

RUN:  python3 scripts/learning/curate_watch_test.py      (exit 0 = all pass)
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))
import curate  # noqa: E402
import loop  # noqa: E402
import watch  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []
EXPECTED_CASES = 23

REAL_CLASSES = REPO / "docs" / "harness" / "failure-classes.example.json"
REAL_STRATEGIES = REPO / "docs" / "strategies"
REAL_STREAM = REPO / "docs" / "status" / "learning" / "stream.jsonl"


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), "" if ok else detail))


def _digest(paths) -> dict:
    """sha256 per existing file. Directories are expanded to their files, recursively."""
    out: dict[str, str] = {}
    for p in paths:
        if p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file():
                    out[str(f)] = hashlib.sha256(f.read_bytes()).hexdigest()
        elif p.is_file():
            out[str(p)] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def _resolved(store, res="contradicted", **kw):
    rid = loop.record(store, kind="commit", subject="push_gate.py",
                      decision="scope the exemption to the parent tree",
                      expectation="no legacy commit blocked and no post-rule commit exempt",
                      origin="real", **kw)
    loop.resolve(store, rid, outcome="a feature branch inherited the exemption for its whole life",
                 resolution=res)
    return rid


def _cases() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        root = tmp / "root"
        # The store's registry is a COPY of the shipped EXAMPLE registry, so the append cases
        # exercise real entry shapes (ids, layout) without that file ever being a write target.
        # (The canonical harness points this at its own failure-class registry, which is that
        # project's incident history and is not part of this distribution.)
        store = loop.Store(root)
        store.classes.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REAL_CLASSES, store.classes)

        # ---- the Reflector's output is a CANDIDATE, never a decision ---------------------
        rid = _resolved(store)
        text = curate.candidate(store, rid)
        check("candidate names the decision, the expectation and the outcome",
              all(s in text for s in ("we decided", "we expected", "what happened")))
        check("candidate states plainly that nothing was written",
              "Nothing has been written" in text)
        check("a CONTRADICTED expectation is routed to a failure class",
              "a failure class" in text)
        held = _resolved(store, res="held")
        check("a HELD expectation is routed to a strategy card",
              "a strategy card" in curate.candidate(store, held))

        open_id = loop.record(store, kind="design", subject="x", decision="ddd",
                              expectation="a prediction long enough to pass the check",
                              origin="real")
        try:
            curate.candidate(store, open_id)
            check("candidate REFUSES an unresolved expectation", False, "it produced a lesson")
        except ValueError:
            check("candidate REFUSES an unresolved expectation", True)

        # ---- id allocation ---------------------------------------------------------------
        reg = {"entries": [{"id": "FC-001"}, {"id": "FC-007"}, {"id": "not-an-id"}]}
        check("next id is max+1 and ignores malformed ids",
              curate.next_class_id(reg) == "FC-008", curate.next_class_id(reg))
        check("next id on an empty registry is FC-001",
              curate.next_class_id({"entries": []}) == "FC-001")

        # ---- THE LOAD-BEARING ONE: append, never rewrite ---------------------------------
        real = json.loads(store.classes.read_text(encoding="utf-8"))
        before_entries = json.dumps(real["entries"], sort_keys=True)
        new_id = curate.add_class(store, rid, "a control is switched off by a caller writing nothing")
        after = json.loads(store.classes.read_text(encoding="utf-8"))
        check("add_class appends exactly one entry",
              len(after["entries"]) == len(real["entries"]) + 1)
        check("EXISTING entries are byte-identical after the append (no rewrite)",
              json.dumps(after["entries"][:-1], sort_keys=True) == before_entries)
        check("the new entry links back to the expectation that produced it",
              str(rid) in json.dumps(after["entries"][-1]))
        check("the new entry starts as a DRAFT (check is null)",
              after["entries"][-1]["check"] is None)
        check("the expectation is updated with its new class id",
              store.con.execute("SELECT failure_class FROM expectation WHERE id=?",
                                (rid,)).fetchone()[0] == new_id)
        try:
            curate.add_class(store, held, "a held expectation must not become a failure class")
            check("add_class REFUSES a held expectation", False, "it wrote one anyway")
        except ValueError:
            check("add_class REFUSES a held expectation", True)

        # ---- STRATEGY CARDS: the success half, and the slug that becomes a filename -------
        card = curate.add_strategy(store, held, "good-card")
        check("add_strategy writes the card inside the store's OWN strategies dir",
              card.is_file() and card.parent == store.strategies)
        check("the card records the prediction and the outcome",
              "Predicted:" in card.read_text() and "Held:" in card.read_text())
        try:
            curate.add_strategy(store, rid, "from-a-contradiction")
            check("add_strategy REFUSES a contradicted expectation", False, "it wrote one anyway")
        except ValueError:
            check("add_strategy REFUSES a contradicted expectation", True)
        held2 = _resolved(store, res="held")
        try:
            curate.add_strategy(store, held2, "../../SECURITY")
            check("add_strategy REFUSES a path-traversing slug", False, "it wrote outside the dir")
        except ValueError:
            check("add_strategy REFUSES a path-traversing slug", True)
        try:
            curate.add_strategy(store, held2, "good-card")
            check("add_strategy REFUSES overwriting an existing card", False, "it overwrote it")
        except ValueError:
            check("add_strategy REFUSES overwriting an existing card", True)

        # ---- THE OTHER LOAD-BEARING ONE: the watcher writes nothing ----------------------
        # The temp set is what the watcher was POINTED at; the real set catches a watcher that
        # still holds a constant aimed at production (which is how the tracked stream got emptied
        # once already). loop.export gives the temp root a real snapshot to be able to damage.
        #
        # ...AND THE SNAPSHOT IS DELIBERATELY LEFT STALE. Exporting and then hashing makes the
        # single most likely mutation — a watcher that calls export() on the store it reads —
        # invisible, because it rewrites byte-identical content. Recording one more row after the
        # export means any write by the watcher CHANGES the file. Measured 2026-08-04: with the
        # export last, `M-watcher-writes` survived the whole suite set; with this row it goes red.
        loop.export(store)
        loop.record(store, kind="design", subject="staleness",
                    decision="leave the snapshot one row behind the database",
                    expectation="any export performed by the watcher changes the snapshot bytes",
                    origin="real")
        (store.root / "docs" / "research" / "platform-capabilities").mkdir(parents=True)
        (watch.research_dir(store) / "x.md").write_text(
            "Last verified: 2026-01-01\nFreshness-window: 30 days\n", encoding="utf-8")
        watched = [store.classes, store.strategies, store.snapshot, store.db,
                   watch.research_dir(store), watch.trial_file(store),
                   REAL_CLASSES, REAL_STRATEGIES, REAL_STREAM]
        before = _digest(watched)
        data = watch.collect(store)
        watch.flags(data)
        watch.render(data)
        check("the watcher mutates NOTHING it reads", _digest(watched) == before,
              "a file changed during a watch run")
        check("...and the watch really produced numbers (an empty report proves nothing)",
              data["expectations"]["total"] > 0 and len(data["research"]) == 1,
              json.dumps(data["expectations"]))
        check("the watcher flags a STALE research file it was pointed at",
              any("research STALE" in f for f in watch.flags(data)), str(watch.flags(data)))
        store.close()

    # ---- the REAL registry and strategy cards were never a write target at all -----------
    check("the REAL failure-class registry was never touched by this suite",
          hashlib.sha256(REAL_CLASSES.read_bytes()).hexdigest() == _REAL_CLASSES_HASH)
    check("the REAL strategy cards were never touched by this suite",
          _digest([REAL_STRATEGIES]) == _REAL_STRATEGIES_DIGEST)


#: Hashed at IMPORT time, before any case constructs anything — the round-5 C1 lesson: a baseline
#: taken after the code under test has already run cannot detect what that code did.
_REAL_CLASSES_HASH = hashlib.sha256(REAL_CLASSES.read_bytes()).hexdigest()
_REAL_STRATEGIES_DIGEST = _digest([REAL_STRATEGIES])


def main() -> int:
    try:
        _cases()
    except Exception as exc:                      # noqa: BLE001
        check("SUITE CRASHED before completing", False, repr(exc))
    ok = sum(1 for _, o, _ in RESULTS if o)
    for name, o, detail in RESULTS:
        print(f"  {'PASS' if o else 'FAIL'}  {name}" + (f"\n        {detail}" if detail else ""))
    print("-" * 62)
    complete = len(RESULTS) == EXPECTED_CASES
    if not complete:
        print(f"  ⛔ ran {len(RESULTS)} case(s), expected {EXPECTED_CASES} — coverage SHRANK")
    print(f"  {ok}/{len(RESULTS)} passed")
    return 0 if (ok == len(RESULTS) and complete) else 1


if __name__ == "__main__":
    sys.exit(main())
