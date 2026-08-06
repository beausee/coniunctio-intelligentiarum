#!/usr/bin/env python3
"""real_shapes_test.py — does the guard recognise the shapes of the owner's ACTUAL credentials?

WHY
  bench.py measures the guard against provider formats *I* invented. This measures it against
  the formats the owner's real providers actually issue — a stronger test, because the synthetic
  corpus can only contain shapes I already thought of.

THE SAFETY DESIGN — read this before changing anything
  Reading a secret into the agent's context is the exact failure this whole guard exists to
  prevent. So the agent never reads them. This script runs LOCALLY, reads the real files
  itself, and prints ONLY:
      * config KEY NAMES (identifiers such as ANTHROPIC_API_KEY — not secrets)
      * whether the guard's PATTERN layer recognised the shape
      * the redaction LABEL when it did
      * aggregate counts
  It never prints a value, real or mutated. A final self-check asserts that no value appears
  anywhere in the output before that output is released — if it ever did, the script aborts.

  This is the same pattern as a credential broker: the machine handles the secret, the agent
  receives only the result. It is what the tool layer should always look like.

WHY THE VALUES ARE MUTATED
  Not because they are printed — they are not — but so that a crash, a traceback, or a future
  careless edit cannot leak a working credential. Mutation is class-preserving: digits stay
  digits, upper stays upper, lower stays lower, punctuation and the leading prefix are kept.
  So `AKIA...`, `sk-ant-...`, `xoxb-...`, `dop_v1_...` keep the shape a detector keys on while
  the secret itself is destroyed.

WHAT IT DELIBERATELY DISABLES
  The known-value layer is switched OFF for this run. The owner's real values are in that list, so
  leaving it on would report ~100% by exact match and measure nothing. Patterns only is the
  honest question: would we catch this credential if we had never seen it before — after a
  rotation, from a new provider, or in a project where that folder does not exist?

USAGE
    python3 scripts/prompt-guard/real_shapes_test.py
"""
from __future__ import annotations

import random
import re
import string
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prompt_guard as G  # noqa: E402

RNG = random.Random(20260723)
MUTATIONS = [
    ("bare", lambda v: v),
    ("in-sentence", lambda v: f"here is the credential {v} for staging"),
    ("quoted", lambda v: f'"{v}"'),
    ("multiline", lambda v: f"use this:\n{v}\nthanks"),
]


def mutate(value: str, keep_prefix: int = 8) -> str:
    """Class-preserving scramble. Keeps the leading prefix (which is what detectors key on)
    and rewrites everything after it, character class by character class."""
    out = list(value[:keep_prefix])
    for ch in value[keep_prefix:]:
        if ch.isdigit():
            out.append(RNG.choice(string.digits))
        elif ch.islower():
            out.append(RNG.choice(string.ascii_lowercase))
        elif ch.isupper():
            out.append(RNG.choice(string.ascii_uppercase))
        else:
            out.append(ch)  # punctuation and separators are structural — keep them
    return "".join(out)


def load_pairs() -> list[tuple[str, str, str]]:
    """(file, key, value) for every parseable assignment. Values stay in memory only."""
    pairs: list[tuple[str, str, str]] = []
    for f in G._secret_files():
        try:
            lines = f.read_text(errors="replace").splitlines()
        except Exception:
            continue
        for line in lines:
            line = line.strip()
            if not line or line.startswith(("#", "//")):
                continue
            m = re.match(r"^([A-Za-z0-9_]+)\s*[=:]\s*(.+)$", line)
            if not m:
                continue
            key, val = m.group(1), m.group(2).strip().strip('"').strip("'")
            if len(val) < 8 or val.startswith("[") or "YOUR" in val.upper():
                continue
            pairs.append((f.name, key, val))
    return pairs


#: Minimum number of REAL credential assignments this measurement must find before its result
#: counts as a measurement. Read from `detector_floor` in .claude/harness-gates.json so there is ONE
#: declaration, not a second hand-maintained copy (the drift disease ADR 0011 exists to cure).
#:
#: THREE STATES, NOT TWO — and this is the whole point (ADR 0012 §3; FC-021 is a three-state
#: condition read with a two-state test). Until 2026-08-01 this printed one line and exited 0 when
#: it found nothing, which is indistinguishable from "evaluated hundreds, found no defect":
#:   * MEASURED, clean   -> exit 0 with the count
#:   * MEASURED, missed  -> exit 1, the guard failed on a real shape
#:   * NOT MEASURED      -> the corpus is absent; say so LOUDLY and never let it read as a pass
#:
#: WHY THE TEMPLATE DECLARES 0. _secret_files() reads REPO/secrets/ and REPO/.env — files that
#: correctly do NOT exist in an unfilled template, because secrets never live in the repo. A floor
#: of 1 here would wedge the suite set permanently red, and a suite that can never be green gets
#: deleted from the validation list within a week (operating discipline #6: a fix that fires on
#: routine work is a fix that gets disabled). A FILLED project raises this, and then a zero corpus
#: is a real failure there. Mechanism is harness-owned; the floor is a project value (the harness-ownership design note).
def _floor() -> int:
    """detector_floor from the gate config; 1 if the config is missing or unreadable.

    Defaults to 1 rather than 0 on a read failure: an unreadable knob must fail toward measuring,
    never toward silence. The template sets it explicitly.
    """
    try:
        cfg = json.loads((G.REPO / ".claude" / "harness-gates.json").read_text(encoding="utf-8"))
        return max(int(cfg.get("detector_floor", 1)), 0)
    except Exception:
        return 1


#: Machine-readable denominator line. The commit gate and scripts/qas/verify.py both look for this
#: exact prefix to tell "measured N real inputs" from "measured nothing"; changing the text breaks
#: their parse. Printed on EVERY path, including the failure path — the whole point is that the
#: denominator is never absent.
ITEMS_PREFIX = "REAL-INPUT-ITEMS:"


def main() -> int:
    G._KNOWN_CACHE = []  # patterns only — see module docstring
    pairs = load_pairs()
    lines_out: list[str] = []
    secret_keys = [(f, k, v) for f, k, v in pairs if G._is_secret_key(k)]
    other_keys = [(f, k, v) for f, k, v in pairs if not G._is_secret_key(k)]

    # THE DENOMINATOR GATE. The floor is measured against the CREDENTIAL-SHAPED keys, not against
    # the raw parse count: those are the only inputs the recall figures below are computed over, so
    # they are the honest denominator. Checking len(pairs) instead would let a file of a hundred
    # non-secret assignments (emails, handles, client ids) report a large corpus while exercising
    # the guard against nothing — and it would then divide by zero computing the percentages.
    # That ZeroDivisionError was reachable before 2026-08-01 and simply never hit, because the
    # only machine that ran this either had real credentials or had no parseable file at all.
    floor = _floor()
    if len(secret_keys) < max(floor, 1):
        # NOT MEASURED — the third state. The denominator is printed FIRST and always, so this can
        # never be skimmed as a pass; the banner says plainly that the guard was not exercised.
        # Exit code is the only thing the floor changes: at floor 0 the project has declared that a
        # missing corpus is expected here (an unfilled template has no secrets by design), so this
        # is reported and not failed. At any floor >= 1 it is a hard red.
        # NOTE: no ⛔ in this banner. That character is the repo's reserved marker for an
        # unresolved STOP point, and verify.py's D9 greps added lines for it — using it here
        # made the verifier report a STOP that does not exist (caught 2026-08-01, same day).
        print(f"{ITEMS_PREFIX} {len(secret_keys)}")
        verdict = "NOT MEASURED" if floor == 0 else "FAILED"
        print(
            f"\n{verdict} — the real-input measurement DID NOT RUN: found {len(secret_keys)} "
            f"credential-shaped key(s) among {len(pairs)} parseable assignment(s); floor is {floor}.\n"
            "   This is NOT a clean bill of health — it is the absence of a measurement. The guard\n"
            "   was not exercised against any real credential shape on this machine.\n"
            f"   Corpus searched: {', '.join(str(p) for p in G._secret_files()) or 'nothing found'}\n"
            "   To measure: run where real credential files live (REPO/secrets/, REPO/.env), or\n"
            "   raise detector_floor in .claude/harness-gates.json once this project HAS a corpus.\n"
            "   Rationale: docs/design/why-tests-pass-but-tools-are-weak.md §5.",
            file=sys.stderr,
        )
        return 0 if floor == 0 else 1

    caught = missed = 0
    by_file: dict[str, list[str]] = {}
    for fname, key, val in secret_keys:
        m = mutate(val)
        labels: set[str] = set()
        hits = 0
        for _name, mut in MUTATIONS:
            found = G._findings(mut(m))
            if found:
                hits += 1
                labels.update(found)
        ok = hits == len(MUTATIONS)
        partial = 0 < hits < len(MUTATIONS)
        if hits:
            caught += 1
        else:
            missed += 1
        mark = "ok  " if ok else ("PART" if partial else "MISS")
        label = ",".join(sorted(labels))[:34] if labels else "—"
        by_file.setdefault(fname, []).append(
            f"   {mark} {key:34s} {hits}/{len(MUTATIONS)}  {label}")

    lines_out.append("Real credential SHAPES vs the guard's pattern layer")
    lines_out.append("(known-value matching disabled on purpose — see docstring)\n")
    for fname in sorted(by_file):
        lines_out.append(f"── {fname}")
        lines_out.extend(sorted(by_file[fname]))
        lines_out.append("")

    total = caught + missed
    lines_out.append("=" * 66)
    # The denominator, machine-readable and first: how many REAL assignments this run actually
    # evaluated. `total` counts only the credential-SHAPED keys, which is the meaningful
    # denominator for the recall figures below; len(pairs) is reported beside it so a corpus that
    # is large but contains no credentials cannot read as a large measurement.
    lines_out.append(f"{ITEMS_PREFIX} {total}   (of {len(pairs)} parseable assignment(s) read)")
    lines_out.append(f"credential-shaped keys tested : {total}")
    lines_out.append(f"  recognised (>=1 mutation)   : {caught}  ({caught/total:.1%})")
    lines_out.append(f"  MISSED entirely             : {missed}  ({missed/total:.1%})")
    lines_out.append(f"non-secret keys skipped       : {len(other_keys)} "
                     f"(emails, handles, client ids — identifiers, not credentials)")
    lines_out.append("=" * 66)

    output = "\n".join(lines_out)

    # ── Release gate: nothing leaves this process containing a value, real or mutated.
    for _f, _k, val in pairs:
        for probe in (val, mutate(val)):
            for seg in (probe, probe[:12], probe[-12:]):
                if len(seg) >= 8 and seg in output:
                    print("ABORT: output would contain credential material. Nothing printed.",
                          file=sys.stderr)
                    return 2
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
