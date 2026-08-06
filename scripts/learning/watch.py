#!/usr/bin/env python3
"""
watch.py — the WATCHER: reads how the harness is actually behaving, compares it to what we know,
and REPORTS. It changes nothing.

WHAT IT IS FOR (the maintainer, 2026-08-02, the ER frame)
    "There could be an agent whose job is just looking on how the harness is working, the errors
    generating, the number of reviews it needs, the time it takes — and also looking at the current
    research and the research that is coming in. This agent would compare, and then report."

    So: two halves. What we learned from OUR OWN work (the expectation stream, the lesson stores,
    what reviews cost) and what the FIELD has published (dated research files). The comparison is
    the output.

THE TWO PROPERTIES THAT MAKE IT SAFE, and neither is optional
    1. IT WRITES NOTHING. Not a store, not a counter, not a queue entry. A watcher that can edit
       what it measures is measuring itself.
    2. AT LEAST ONE INPUT IT DOES NOT CONTROL. Every number below is computed from a file this
       program never writes — the event stream (loop.py), the registries, the review trial. The
       reason is specific: a watcher that under-reports does not produce a visible symptom, it
       produces a QUIETER REPORT, and quiet reads as good news. That is the one failure class
       observe-and-adjust cannot catch by itself, because the broken thing is the signal the loop
       runs on.

MOSTLY NOT A MODEL. Everything here is arithmetic over structured data, done in plain Python —
counting, comparing dates. A model's only job is to read the DIGEST this prints (a few hundred
tokens) and say what is notable. It must never be handed the stores themselves: feeding a model the
whole accumulated corpus is the front-loading mistake that makes memory perform WORSE than no memory
(EvoMemBench, at 128K several methods fall below the no-memory baseline).

THIS FILE gates nothing — it prints. The `expectation` field it reports on IS enforced at the
commit boundary (verification_gate), so do not read "the watcher changes nothing" as "the loop has
no teeth": those are different statements about different files.

EVERY PATH COMES FROM A loop.Store, so `--root` points the whole watcher at another tree. It reads
    only; the root exists so the suite can prove the no-write property against a tree it fully
    controls, rather than by trusting that the real one happened not to change.

SCOPE NOTE (2026-08-04): the "lessons" half of this report — draft/finished/proven counts over the
    failure-class registry — was removed with curate.lifecycle when the loop's periphery was parked
    (the maintainer, away-queue rank 41). What remains is the prediction stream, the research clock and the
    review-cost ledger. The registry's still-prose count has not vanished from view: the SessionStart
    banner (session_gate._learning_health) computes it directly from the registry.

RUN:  python3 scripts/learning/watch.py            (add --json for machine output)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import loop  # noqa: E402

#: How long a prediction may sit unresolved before it is a problem rather than a pending item.
#: Short on purpose: an expectation nobody went back to within a fortnight is one nobody intends to
#: go back to, and the whole loop turns on resolutions actually happening.
STALE_EXPECTATION_DAYS = 14


def research_dir(store: loop.Store) -> Path:
    return store.root / "docs" / "research" / "platform-capabilities"


def trial_file(store: loop.Store) -> Path:
    return store.root / "docs" / "status" / "review-strategy-trial.json"


def _days_since(iso: str) -> int | None:
    try:
        return (date.today() - datetime.strptime(iso[:10], "%Y-%m-%d").date()).days
    except Exception:
        return None


def research_freshness(store: loop.Store) -> list[dict]:
    """Age vs declared window for every dated research file. The 'experience of others' half."""
    out = []
    research = research_dir(store)
    if not research.is_dir():
        return out
    for f in sorted(research.glob("*.md")):
        # README.md documents the FOLDER; it is not a dated research file. check_knowledge_freshness
        # in scripts/check-harness.py skips it for the same reason, and the two must agree — a
        # watcher that flags a file the real checker passes trains the reader to ignore the watcher.
        if f.name == "README.md":
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        vm = re.search(r"Last verified:\**\s*(\d{4}-\d{2}-\d{2})", text)
        wm = re.search(r"Freshness-window:\**\s*(\d{1,3})\s*days", text)
        if not vm:
            out.append({"file": f.name, "age_days": None, "window": None, "stale": True,
                        "note": "no 'Last verified' line — cannot tell if it is current"})
            continue
        age, win = _days_since(vm.group(1)), int(wm.group(1)) if wm else 45
        out.append({"file": f.name, "age_days": age, "window": win,
                    "stale": age is not None and age > win})
    return out


def review_cost(store: loop.Store) -> dict:
    """What independent review has actually cost and found. An input the watcher never writes."""
    trial = trial_file(store)
    if not trial.is_file():
        return {"runs": 0}
    try:
        t = json.loads(trial.read_text(encoding="utf-8"))
    except Exception:
        return {"runs": 0, "note": "trial file unreadable"}
    runs = t.get("runs", [])
    rounds = [r for run in runs for r in run.get("rounds", [])]
    return {
        "runs": len(runs),
        "rounds": len(rounds),
        "findings": sum(r.get("findings_total", 0) for r in rounds),
        "blocking": sum(r.get("findings_blocking", 0) for r in rounds),
        "minutes": sum(r.get("wall_clock_minutes", 0) for r in rounds),
        "escapes": sum(run.get("escapes_so_far", 0) for run in runs),
    }


def collect(store: loop.Store) -> dict:
    rep = loop.report(store)
    fresh = research_freshness(store)
    stale_open = [dict(r) for r in loop.open_rows(store)
                  if (d := _days_since(r["created"])) is not None and d > STALE_EXPECTATION_DAYS]
    return {"expectations": rep, "research": fresh,
            "review": review_cost(store), "stale_open": stale_open}


def flags(data: dict) -> list[str]:
    """The comparison — what is worth a human's attention. Ordered most-actionable first."""
    out: list[str] = []
    e = data["expectations"]

    if e["total"] and e["never_resolved_pct"] >= 50:
        out.append(f"THEATRE RISK: {e['never_resolved_pct']}% of predictions were never resolved. "
                   f"A field written and never checked measures nothing.")
    if data["stale_open"]:
        out.append(f"{len(data['stale_open'])} prediction(s) unresolved for over "
                   f"{STALE_EXPECTATION_DAYS} days — resolve or retire them.")
    for cid, n in e["recurrence"].items():
        if n >= 3:
            out.append(f"⛔ {cid} has recurred {n} times. The maintainer's standard is that the SAME "
                       f"error twice is the failure. Three means the loop is scaffolding around "
                       f"something that is not happening — report it, do not explain it away.")
        elif n == 2:
            out.append(f"{cid} has recurred {n} times — one more and the loop has failed its test.")
    for r in data["research"]:
        if not r["stale"]:
            continue
        # An UNDATED file and an OVERDUE one are different problems and must not print the same
        # sentence — reporting "None days old" is a detector describing its own confusion as a
        # finding about the world (FC-016).
        out.append(f"research UNDATED: {r['file']} — {r.get('note', 'no date')}"
                   if r["age_days"] is None else
                   f"research STALE: {r['file']} is {r['age_days']}d old "
                   f"(window {r['window']}d) — the field may have moved.")
    if e["enforcement_due"]:
        out.append("away-queue rank 38 is DUE: 20+ resolutions reached, so observe mode has served "
                   "its purpose. Turn enforcement on or record why not.")
    if not out:
        out.append("nothing flagged. NOTE: an empty report is also what a broken watcher prints — "
                   "the counts above are the evidence that it ran.")
    return out


def render(data: dict) -> str:
    e, rv = data["expectations"], data["review"]
    lines = ["harness watcher — observe mode, changes nothing", "=" * 62,
             f"predictions   {e['total']} real · {e['resolved']} resolved "
             f"({e['held']} held, {e['contradicted']} contradicted) · {e['unchecked']} open",
             f"review        {rv.get('rounds', 0)} round(s) over {rv.get('runs', 0)} item(s) · "
             f"{rv.get('findings', 0)} findings ({rv.get('blocking', 0)} blocking) · "
             f"{rv.get('minutes', 0)} min · {rv.get('escapes', 0)} escapes",
             f"research      {sum(1 for r in data['research'] if r['stale'])} stale of "
             f"{len(data['research'])}",
             "-" * 62]
    lines += [f"  • {f}" for f in flags(data)]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="Learning-loop watcher (reports, changes nothing)")
    # --root, not --db: one root for every file this reads. See loop.Store.
    ap.add_argument("--root", default=None,
                    help="point the whole store at another tree (tests use this)")
    ap.add_argument("--json", action="store_true", help="machine output for a model to read")
    a = ap.parse_args()
    store = loop.Store(a.root)
    data = collect(store)
    print(json.dumps({**data, "flags": flags(data)}, indent=2) if a.json else render(data))
    return 0


if __name__ == "__main__":
    sys.exit(main())
