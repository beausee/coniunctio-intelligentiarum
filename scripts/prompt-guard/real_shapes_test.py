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


def main() -> int:
    G._KNOWN_CACHE = []  # patterns only — see module docstring
    pairs = load_pairs()
    if not pairs:
        print("no parseable credential assignments found")
        return 0

    lines_out: list[str] = []
    secret_keys = [(f, k, v) for f, k, v in pairs if G._is_secret_key(k)]
    other_keys = [(f, k, v) for f, k, v in pairs if not G._is_secret_key(k)]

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
