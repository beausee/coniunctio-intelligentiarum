#!/usr/bin/env python3
"""away_queue_test.py — mutation tests for check-harness.py's check_away_queue() (ADR 0009 Phase 2).

House rule: a check that cannot fail reports safety it does not provide (the rule_owners_test
lesson). Each case below INJECTS one schema defect into a copy of the real queue and asserts the
validator FIRES; the final case asserts the real, un-mutated queue passes. The validator is
imported and pointed at a temp file (module attribute patch) — no subprocess, no repo mutation.

Cases:
  Q1  real queue, unmutated              → no problems (baseline)
  Q2  item missing 'actionable'          → fires (a drain run may not guess)
  Q3  actionable:false, blocked_on empty → fires (protection must not live in prose)
  Q4  actionable:true, no acceptance     → fires (a loop cannot know done)
  Q5  duplicate ranks                    → fires (drain order ambiguous)
  Q6  unreadable JSON                    → fires loudly (never a silent no-op)
  Q7  missing file                       → SKIPPED, not failed (adoption is optional)
"""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
# Two corpora, two jobs. The LIVE queue (when present) is validated as-is — Q1 proves the real
# file is clean, empty queue included. The MUTATION cases need a populated, schema-true corpus
# to break one field at a time, so they run against the shipped example (which is exactly what
# it exists to be); a template seed or a fresh adopter has an empty live queue, and mutating
# item #0 of an empty list is an IndexError, not a test.
QUEUE = REPO / "docs" / "status" / "away-queue.json"
if not QUEUE.is_file():
    QUEUE = REPO / "docs" / "status" / "away-queue.example.json"
EXAMPLE = REPO / "docs" / "status" / "away-queue.example.json"

spec = importlib.util.spec_from_file_location("check_harness", REPO / "scripts" / "check-harness.py")
ch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ch)

RESULTS: list[tuple[str, bool, str]] = []


def run_on(data) -> list[str]:
    """Run check_away_queue against arbitrary queue content via a temp file."""
    tmp = Path(tempfile.mkstemp(suffix=".json")[1])
    if isinstance(data, (dict, list)):
        tmp.write_text(json.dumps(data, ensure_ascii=False))
    elif data is None:
        tmp.unlink()
    else:
        tmp.write_text(data)
    old = ch.AWAY_QUEUE
    ch.AWAY_QUEUE = tmp
    try:
        return ch.check_away_queue()
    finally:
        ch.AWAY_QUEUE = old
        tmp.unlink(missing_ok=True)


def case(name: str, ok: bool, detail: str) -> None:
    RESULTS.append((name, ok, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}: {detail}")


def main() -> int:
    real = json.loads(QUEUE.read_text(encoding="utf-8"))

    probs = run_on(real)
    case("Q1-real-queue-clean", probs == [], f"{len(probs)} problem(s): {probs[:2]}")

    # Mutation corpus: the shipped example when the live queue is too small to mutate
    # (see the comment on QUEUE/EXAMPLE above).
    if len(real.get("queue", [])) < 2:
        real = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        probs = run_on(real)
        case("Q1b-example-corpus-clean", probs == [], f"{len(probs)} problem(s): {probs[:2]}")

    m = json.loads(json.dumps(real))
    del m["queue"][0]["actionable"]
    case("Q2-missing-actionable", any("actionable" in p for p in run_on(m)), "validator fired")

    m = json.loads(json.dumps(real))
    m["queue"][0]["actionable"] = False
    m["queue"][0]["blocked_on"] = ""
    case("Q3-blocked-without-reason", any("blocked_on" in p for p in run_on(m)), "validator fired")

    m = json.loads(json.dumps(real))
    m["queue"][0]["actionable"] = True
    m["queue"][0]["acceptance"] = None
    case("Q4-actionable-without-acceptance", any("acceptance" in p for p in run_on(m)), "validator fired")

    m = json.loads(json.dumps(real))
    m["queue"][1]["rank"] = m["queue"][0]["rank"]
    case("Q5-duplicate-rank", any("duplicate rank" in p for p in run_on(m)), "validator fired")

    case("Q6-unreadable-json", any("unreadable" in p for p in run_on("{not json")), "loud, not silent")

    case("Q7-missing-file-skipped", run_on(None) == [], "skipped, not failed")

    ok = sum(1 for _, o, _ in RESULTS if o)
    print(f"\n{ok}/{len(RESULTS)} mutation cases passed")
    return 0 if ok == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
