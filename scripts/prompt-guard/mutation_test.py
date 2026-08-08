#!/usr/bin/env python3
"""mutation_test.py — break the guard on purpose and check that the tests notice.

WHY THIS EXISTS — the problem it solves is not bugs, it is CIRCULARITY.
  The same author wrote `prompt_guard.py` and its self-test, so they agree by construction. A
  passing suite proves the code does what the author intended; it says nothing about whether the
  tests could ever have FAILED. Two rounds of escalating rigour did not fix that: 27 hand-written
  cases passed, then an 11,214-case generated benchmark reported 92% — and both were measuring the
  author's imagination. Against the owner's real credentials the true figure was 8.8%.

  Mutation testing sidesteps the author entirely. It does not ask whether the tests are thoughtful.
  It damages the code and asks a mechanical question: **did anything go red?** A test suite that
  stays green while the guard is disabled is not a test suite.

WHAT IT FOUND ON FIRST RUN (2026-07-23) — score 4/8 = 50%.
  The misses were not detector bugs, they were **whole untested code paths**. Forcing the override
  permanently on — so the guard NEVER blocks anything — left the suite PASSING. So did neutering the
  known-value loader. The tests exercised `_findings` (does it recognise a secret) and never
  `check_prompt` (does it actually block). *The part that protects the owner had no coverage at all.*
  Adding control-flow cases to the self-test took the score to 7/7 = 100%.

HOW TO READ THE SCORE
  Each mutation is a deliberate, realistic breakage. **CAUGHT** = the self-test failed, which is the
  good outcome. **MISSED** = the guard was broken and the tests said fine — investigate that line.
  Beware *equivalent mutants*: a change that does not alter behaviour cannot be caught and is not a
  real miss. Two of the original eight were arguably equivalent, so read the first score as ~50–60%.

WHEN TO RUN
  After changing `prompt_guard.py` or its self-test, and before claiming the guard works. It is
  seconds, needs no dependencies, and never touches the real guard — mutants are written to a
  temporary sibling file which is always removed.

USAGE
    python3 scripts/prompt-guard/mutation_test.py
Exit 0 = every mutation caught · 1 = at least one survived (a real coverage hole).
"""
from __future__ import annotations

import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
TARGET = HERE / "prompt_guard.py"
MUTANT = HERE / "_mutant.py"

# (label, find, replace) — each should represent a realistic way the guard could break or be
# sabotaged. Prefer mutations that DISABLE PROTECTION over cosmetic ones: the question is
# "would we notice if this stopped protecting the owner?"
MUTATIONS: list[tuple[str, str, str]] = [
    ("known-value layer disabled",
     "if not _is_secret_key(name):\n                continue", "if False:\n                continue"),
    ("value-length filter neutered (loads nothing)",
     "if len(val) < 8 or", "if len(val) < 9999 or"),
    ("override always on — guard never blocks",
     "if OVERRIDE in text:", "if True:"),
    ("`cat` treated as metadata-only",
     '_METADATA_ONLY = ("ls", "find"', '_METADATA_ONLY = ("cat", "ls", "find"'),
    ("secret-path .env branch removed",
     r'r"(^|/)\.env(\..+)?$"', r'r"(^|/)__never_matches__$"'),
    ("heredoc stripping eats the whole command",
     "out.append(line)", "pass"),
    ("block() no longer exits 2 — nothing is ever refused",
     "sys.exit(2)", "sys.exit(0)"),
]


def main() -> int:
    src = TARGET.read_text()
    caught = total = 0
    print(f"mutation testing {TARGET.name} — CAUGHT means the self-test failed, which is good\n")
    try:
        for label, find, repl in MUTATIONS:
            if find not in src:
                print(f"  SKIP    {label}  (anchor no longer present — update this mutation)")
                continue
            total += 1
            MUTANT.write_text(src.replace(find, repl, 1))
            r = subprocess.run([sys.executable, str(MUTANT), "selftest"],
                               capture_output=True, text=True)
            ok = r.returncode != 0
            caught += ok
            print(f"  {'CAUGHT' if ok else 'MISSED'}  {label}")
    finally:
        MUTANT.unlink(missing_ok=True)

    if not total:
        print("\nno mutations applied — the anchors have drifted; fix this file")
        return 1
    print(f"\nmutation score: {caught}/{total} = {caught/total:.0%}")
    if caught < total:
        print("A mutation SURVIVED: the guard was broken and the tests passed. That line is "
              "untested — add a case that fails when it is wrong.")
        return 1
    print("Every deliberate breakage was noticed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
