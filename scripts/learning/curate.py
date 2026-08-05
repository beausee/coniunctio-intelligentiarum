#!/usr/bin/env python3
"""
curate.py — the CURATOR: routes a resolved expectation into a lesson store, deterministically.

THE ROLE SPLIT THIS IMPLEMENTS (the third component of the loop)
    Generator  the seat doing the work.
    Reflector  the seat (or a local model) writing a CANDIDATE lesson in plain language.
    Curator    THIS FILE. Assigns ids, appends, links. It is plain code and it holds no opinions.

    Why the split is not decoration. ACE (arXiv 2510.04618) measured what happens when a model
    rewrites an accumulated store: 18,282 tokens at 66.7% accuracy became 122 tokens at 57.1% in a
    single step — below the no-store baseline. Their fix is a curator that merges with non-LLM
    logic. Ours is this file. NOTHING HERE CALLS A MODEL, and nothing here rewrites an existing
    entry: entries are appended, never edited in place.

    And RulePI (arXiv 2607.20668, July 2026) measured the other half: humans writing the lesson
    works (+5.0 points from 3 examples); automation writing it does not (16 of 32 generated rules
    were malformed) and the automated validator that was supposed to filter them ACCEPTED a rule
    costing 20 points while rejecting one worth 5. So this tool never decides whether a lesson is
    good. It prints a candidate for the maintainer, and only writes what he approves.

SCOPE — DELIBERATELY PARKED (a ruling by the maintainer, 2026-08-04, away-queue rank 41)
    This file used to also carry local-model SCREENING, a HARM LEDGER, QUARANTINE (which MOVED
    strategy cards on measured harm) and a registry LIFECYCLE report. All of it is gone — deleted,
    not commented out, because git history is the archive and dormant machinery that "might come
    back" is the thing nobody maintains and every reviewer has to read.

    The ruling that removed it: keep the PREDICTION STREAM, park everything the stream has not yet
    earned. Measured when the ruling was made — the loop's entire produced value in its lifetime was
    ONE stream row that contradicted its author, which cost a schema and one INSERT. The parked
    machinery had produced NOTHING and hosted two of round 5's three CRITICAL findings (`quarantine`
    took an unvalidated slug and was an arbitrary-file-move primitive; the module's real-repo path
    constants were the same latent shape as the `--db` data loss). Bring a piece back when the
    stream produces the number that justifies it, not before.

WHERE COUNTERS LIVE — and where they must NOT
    Counters are DERIVED from the event stream (loop.py's views). This file deliberately does NOT
    write a count into failure-classes.json or a strategy card, because a stored count is a second
    truth that can disagree with the stream. If you want a number, ask the stream. The plan's rule:
    if a counter and the stream disagree, the stream wins.

EVERY PATH COMES FROM THE STORE, none from a module constant (round-5 M6). `store.classes` and
    `store.strategies` are derived from the same root as the event stream, so pointing the loop at
    a throwaway tree points THIS file there too. The previous version held `CLASSES`/`STRATEGIES`
    as module constants aimed at the real repo, and the suite survived only by monkeypatching them
    — which is the same shape as the `--db` defect that emptied the tracked snapshot, one file over.

RUN
    python3 scripts/learning/curate.py candidate 4
    python3 scripts/learning/curate.py add-class --from 4 --class "<one sentence>" [--check ...]
    python3 scripts/learning/curate.py add-strategy --from 4 --slug <kebab-name>
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import loop  # noqa: E402

FC_ID = re.compile(r"^FC-(\d{3})$")


def load_classes(store: loop.Store) -> dict:
    """The failure-class registry for this store's root."""
    return json.loads(store.classes.read_text(encoding="utf-8"))


def next_class_id(reg: dict) -> str:
    """The next free FC id. Deterministic — max+1, never a gap-filler.

    Reusing a retired id would silently re-point every citation that already names it, which is
    FC-005 (a reference that no longer resolves) inverted into something worse: a reference that
    resolves to the WRONG thing.
    """
    nums = [int(m.group(1)) for e in reg.get("entries", [])
            if isinstance(e.get("id"), str) and (m := FC_ID.match(e["id"]))]
    return f"FC-{max(nums, default=0) + 1:03d}"


def candidate(store: loop.Store, rid: int) -> str:
    """Plain-language candidate lesson for the maintainer — the Reflector's output, formatted.

    Deliberately NOT a decision. The maintainer asked (2026-08-02) that a lesson reach him in a form
    he can understand and that he writes it. This is the form.
    """
    r = store.con.execute("SELECT * FROM expectation WHERE id=?", (rid,)).fetchone()
    if r is None:
        raise LookupError(f"no expectation with id {rid}")
    if r["resolution"] is None:
        raise ValueError(f"expectation {rid} is not resolved yet — there is nothing to learn from "
                         "a prediction whose outcome is unknown")
    contradicted = r["resolution"] == "contradicted"
    verdict = "CONTRADICTED" if contradicted else "HELD"
    dest = ("a failure class — something went wrong that could go wrong again" if contradicted else
            "a strategy card — this worked and should become the way we do it")
    accept = (f"    curate.py add-class --from {rid} --class \"<the general shape, one sentence>\""
              if contradicted else
              f"    curate.py add-strategy --from {rid} --slug <kebab-name>")
    return (f"CANDIDATE LESSON from expectation {rid}  [{verdict}]\n"
            f"  about        : {r['subject']}\n"
            f"  we decided   : {r['decision']}\n"
            f"  we expected  : {r['expectation']}\n"
            f"  what happened: {r['outcome']}\n"
            f"  would become : {dest}\n"
            f"\n  Nothing has been written. To accept:\n"
            f"{accept}\n")


def add_class(store: loop.Store, rid: int, sentence: str, check: str | None = None) -> str:
    """Append a new failure class, link it to the expectation that produced it. Returns the id.

    APPEND ONLY. Existing entries are never touched — that is the context-collapse defence, and it
    is also what makes the file reviewable in a diff.
    """
    con = store.con
    row = con.execute("SELECT * FROM expectation WHERE id=?", (rid,)).fetchone()
    if row is None:
        raise LookupError(f"no expectation with id {rid}")
    if row["resolution"] != "contradicted":
        raise ValueError("only a CONTRADICTED expectation becomes a failure class; a held one "
                         "becomes a strategy card")
    reg = load_classes(store)
    new_id = next_class_id(reg)
    reg["entries"].append({
        "id": new_id,
        "incident": {
            "date": row["resolved"] or date.today().isoformat(),
            "what": f"{row['subject']}: decided {row['decision']}; expected {row['expectation']}; "
                    f"instead {row['outcome']}",
            "evidence": f"learning loop expectation {rid} "
                        f"(docs/status/learning/stream.jsonl)",
        },
        "class": sentence.strip(),
        # A new class starts as a DRAFT: prose, no check. "We wrote it down" is not the same as
        # "it cannot happen again"; the `check` and `teeth` fields are what carry that difference,
        # and scripts/check-harness.py is what counts them.
        "check": check,
        "teeth": None,
        "last_verified": date.today().isoformat(),
        "strategy": None,
        "related": None,
    })
    store.classes.write_text(json.dumps(reg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    con.execute("UPDATE expectation SET failure_class=? WHERE id=?", (new_id, rid))
    con.commit()
    return new_id


def add_strategy(store: loop.Store, rid: int, slug: str) -> Path:
    """Create a strategy card from a HELD expectation. Returns the card path.

    The success half of the loop. A contradicted expectation becomes a failure class ("never get
    caught twice"); a held one becomes a card ("this is now protocol"). ReasoningBank's finding is
    that learning from what WORKED is what keeps a store useful as it grows — a store fed only by
    failure records what to avoid and never what to do.

    The card is a STUB on purpose: frontmatter, the evidence, and headings for the maintainer or the
    seat to fill. Generating prose here would put a model's opinion into the store, which is the one
    thing the curator must never do.

    THE SLUG BECOMES A FILENAME, so it is validated here as well as in loop._check_slug. That is
    not a redundant copy of a rule — it is the same rule enforced at the point of ACTION, which is
    the D10 posture: a validator upstream is not a boundary where the file move happens. Both call
    the same regex (loop.SLUG_RE).
    """
    con = store.con
    row = con.execute("SELECT * FROM expectation WHERE id=?", (rid,)).fetchone()
    if row is None:
        raise LookupError(f"no expectation with id {rid}")
    if row["resolution"] != "held":
        raise ValueError("only a HELD expectation becomes a strategy card; a contradicted one "
                         "becomes a failure class")
    loop._check_slug(slug)
    store.strategies.mkdir(parents=True, exist_ok=True)
    card = store.strategies / f"{slug}.md"
    # Resolve and compare parents, so a slug that ever slips past the regex still cannot write
    # outside the strategy directory. Belt and braces at the line that touches the filesystem.
    if card.resolve().parent != store.strategies.resolve():
        raise ValueError(f"{slug!r} does not resolve inside {store.strategies}")
    if card.exists():
        raise ValueError(f"{card.name} already exists — a card is appended, never overwritten")
    card.write_text(
        f"---\nname: {slug}\n"
        f"when: {row['decision']}\n"
        f"---\n\n"
        f"# {slug.replace('-', ' ')}\n\n"
        f"## When this applies\n\n{row['subject']} — {row['decision']}\n\n"
        f"## Why it is here\n\n"
        f"Predicted: {row['expectation']}\n\n"
        f"Held: {row['outcome']}\n\n"
        f"Evidence: learning-loop expectation {rid} (docs/status/learning/stream.jsonl), "
        f"resolved {row['resolved']}.\n\n"
        f"## Limits\n\n"
        f"TO BE FILLED. A card with no stated limits gets applied where it does not fit.\n",
        encoding="utf-8")
    con.execute("UPDATE expectation SET strategy=? WHERE id=?", (slug, rid))
    con.commit()
    return card


def main() -> int:
    ap = argparse.ArgumentParser(description="Curator — routes resolved expectations into lessons")
    # --root, not --db: one root for the stream, the registry and the cards. See loop.Store.
    ap.add_argument("--root", default=None,
                    help="point the whole store at another tree (tests use this)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("candidate", help="print a plain-language candidate lesson for the maintainer")
    c.add_argument("id", type=int)

    a = sub.add_parser("add-class", help="append a NEW failure class from a contradicted expectation")
    a.add_argument("--from", dest="rid", type=int, required=True)
    a.add_argument("--class", dest="sentence", required=True)
    a.add_argument("--check", default=None)

    st = sub.add_parser("add-strategy", help="create a strategy card from a HELD expectation")
    st.add_argument("--from", dest="rid", type=int, required=True)
    st.add_argument("--slug", required=True)

    args = ap.parse_args()
    store = loop.Store(args.root)
    try:
        if args.cmd == "candidate":
            print(candidate(store, args.id))
        elif args.cmd == "add-class":
            print(f"appended {add_class(store, args.rid, args.sentence, args.check)} "
                  f"to {store.classes.relative_to(store.root)}")
        elif args.cmd == "add-strategy":
            print(f"created {add_strategy(store, args.rid, args.slug).relative_to(store.root)}")
    except (LookupError, ValueError) as exc:
        print(f"⛔ {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
