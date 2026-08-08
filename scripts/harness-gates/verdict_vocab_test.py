#!/usr/bin/env python3
"""verdict_vocab_test.py — mutation tests for check-harness.py's check_verdict_vocab()
(away-queue rank 16 in the origin project).

House rule (docs/design/why-tests-pass-but-tools-are-weak.md): a check that cannot fail reports safety it
does not provide. This deliberately never touches the REAL scripts/harness-gates/ files — they
are hot-path enforcement, not a test fixture (and the task that built this check said so
explicitly). Instead it builds a throwaway COPY of the corpus in a temp dir, mutates ONE thing per
case, and points check_verdict_vocab() at the copy via its `root` parameter — same shape as
away_queue_test.py's sibling pattern (import check-harness.py as a module, drive the check
function directly, no subprocess, no repo mutation).

Cases:
  V1  real corpus, unmutated                            -> no problems (baseline)
  V2  watchdog membership test misspells "BLOCKED"      -> fires (the 2026-07-26 seam, reproduced)
  V3  watchdog drops the legacy "block" match entirely  -> fires (log HISTORY would undercount)
  V4  a producer bypasses V_* with a bare literal verdict -> fires (constant-bypass guard)
  V5  verify.py's qas vocabulary drifts from the table  -> fires (the WIDENED scan — the half of
      FC-003's class that sat outside the scan surface entirely until 2026-07-29; away-queue
      rank 4's acceptance case: a planted out-of-scope drift is caught)
  V6  a producer is added to the table's producers list
      with no matching vocabulary row                   -> fires (the invisible-fork move a NEW
      producer would make; FC-003)
  V7  the mapping block silently loses a live verdict   -> fires (a verdict may not exist without
      an explicit counterpart-or-(none) decision)
  V8  the mapping block is EMPTIED entirely             -> fires (QAS finding on the V7 build:
      with `if mapping and ...` the completeness invariant self-disabled — one deleted line
      fired, all lines deleted fired nothing; the block must fail closed like the other two)

The V1 baseline covers the FULL widened surface: the corpus now includes the canonical table
(docs/harness/verdict-vocabulary.md) and scripts/qas/verify.py, so V1 proves table, producers
and both vocabularies agree unmutated, while V2-V4 prove the original scan still bites on a
corpus where the table part is healthy.
"""
from __future__ import annotations

import importlib.util
import re
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
HG_DIR = REPO / "scripts" / "harness-gates"
CORPUS_FILES = ("verification_gate.py", "session_gate.py", "commit_gate.py", "push_gate.py")
#: The widened scan surface (ADR 0013 kernel §1): the canonical table and the second producer,
#: copied repo-relative so check_verdict_vocab()'s mode-3 paths resolve inside the fake root.
TABLE_REL = "docs/harness/verdict-vocabulary.md"
QAS_REL = "scripts/qas/verify.py"

spec = importlib.util.spec_from_file_location("check_harness", REPO / "scripts" / "check-harness.py")
ch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ch)

RESULTS: list[tuple[str, bool, str]] = []


def _corpus(tmp: Path,
            mutate_session_gate: Callable[[str], str] | None = None,
            mutate_producer: tuple[str, str] | None = None,
            mutate_verify: Callable[[str], str] | None = None,
            mutate_table: Callable[[str], str] | None = None,
            extra_files: dict[str, str] | None = None) -> Path:
    """Copy the real verdict corpus into `tmp`, optionally mutated. Returns `tmp`
    (the fake repo root check_verdict_vocab() should be pointed at).

    The corpus is scripts/harness-gates/'s .py files PLUS the widened scan surface: the canonical
    table (TABLE_REL) and the qas producer (QAS_REL), copied at their repo-relative paths.

    mutate_session_gate: applied to the COPIED session_gate.py text before writing it out.
    mutate_producer: (filename, extra_line) appended to that copied producer file — simulates a
    future producer that logs a verdict without going through the V_* constants. The copy is never
    imported or executed, only regex-scanned as text, so it need not stay valid Python.
    mutate_verify / mutate_table: same shape as mutate_session_gate, applied to the copied
    verify.py / verdict-vocabulary.md — the widened-scan mutation points.
    extra_files: {repo-relative path: content} written into the fake root — lets a case invent a
    NEW producer file so the "listed but undeclared" finding fires on the right rule, not on a
    missing file.
    """
    dest = tmp / "scripts" / "harness-gates"
    dest.mkdir(parents=True, exist_ok=True)
    for name in CORPUS_FILES:
        src = HG_DIR / name
        if not src.is_file():
            continue
        text = src.read_text(encoding="utf-8")
        if name == "session_gate.py" and mutate_session_gate:
            text = mutate_session_gate(text)
        if mutate_producer and name == mutate_producer[0]:
            text = text.rstrip("\n") + "\n" + mutate_producer[1] + "\n"
        (dest / name).write_text(text, encoding="utf-8")
    for rel, mutate in ((QAS_REL, mutate_verify), (TABLE_REL, mutate_table)):
        src = REPO / rel
        if not src.is_file():
            continue
        text = src.read_text(encoding="utf-8")
        if mutate:
            text = mutate(text)
        out = tmp / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
    for rel, content in (extra_files or {}).items():
        out = tmp / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(content, encoding="utf-8")
    return tmp


def case(name: str, ok: bool, detail: str) -> None:
    RESULTS.append((name, ok, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}: {detail}")


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        root = _corpus(Path(td))
        probs = ch.check_verdict_vocab(root)
        case("V1-real-corpus-clean", probs == [], f"{len(probs)} problem(s): {probs[:2]}")

    with tempfile.TemporaryDirectory() as td:
        root = _corpus(Path(td), mutate_session_gate=lambda t: t.replace(
            '"\\tBLOCKED\\t"', '"\\tBLOKED\\t"'))
        probs = ch.check_verdict_vocab(root)
        case("V2-watchdog-misspells-BLOCKED",
             probs != [] and any("BLOCKED" in p for p in probs), f"fired: {probs[:1]}")

    with tempfile.TemporaryDirectory() as td:
        root = _corpus(Path(td), mutate_session_gate=lambda t: t.replace(
            ' or "\\tblock\\t" in ln', ""))
        probs = ch.check_verdict_vocab(root)
        case("V3-watchdog-drops-legacy-block",
             probs != [] and any("block" in p for p in probs), f"fired: {probs[:1]}")

    with tempfile.TemporaryDirectory() as td:
        root = _corpus(Path(td), mutate_producer=(
            "commit_gate.py",
            '    _log(root, "surprise", "a future producer bypassing V_*")'))
        probs = ch.check_verdict_vocab(root)
        case("V4-producer-bypasses-V-constants",
             probs != [] and any("surprise" in p for p in probs), f"fired: {probs[:1]}")

    # V5 — the widened scan's acceptance case (away-queue rank 4): a drift planted in verify.py,
    # the file the pre-widening check never read. The mutated spelling is exactly the fork the
    # 2026-07-26 incident had ('block' vs 'BLOCKED' — a one-character vocabulary split).
    with tempfile.TemporaryDirectory() as td:
        root = _corpus(Path(td), mutate_verify=lambda t: t.replace(
            '"NEEDS-OWNER"', '"NEEDS_OWNER"'))
        probs = ch.check_verdict_vocab(root)
        case("V5-verify-vocab-drift",
             probs != [] and any("NEEDS_OWNER" in p and "verify.py" in p for p in probs),
             f"fired: {probs[:1]}")

    # V6 — a new producer is added to the table's producers list (the file exists!) but nobody
    # declared its vocabulary: the exact move by which a third vocabulary forks invisibly.
    with tempfile.TemporaryDirectory() as td:
        root = _corpus(
            Path(td),
            mutate_table=lambda t: t.replace(
                "scripts/qas/verify.py :: qas\n",
                "scripts/qas/verify.py :: qas\nscripts/qas/next_verifier.py :: next-verifier\n"),
            extra_files={"scripts/qas/next_verifier.py":
                         '"""A future producer emitting verdicts."""\nVERDICT = "MAYBE"\n'})
        probs = ch.check_verdict_vocab(root)
        case("V6-producer-listed-but-undeclared",
             probs != [] and any("next-verifier" in p and "no such vocabulary row" in p
                                 for p in probs),
             f"fired: {probs[:1]}")

    # V7 — the mapping quietly loses a live verdict: reconciliation is the point, so a verdict
    # with no explicit counterpart-or-(none) decision must fail, not slide.
    with tempfile.TemporaryDirectory() as td:
        root = _corpus(Path(td), mutate_table=lambda t: t.replace(
            "override <-> (none)\n", ""))
        probs = ch.check_verdict_vocab(root)
        case("V7-mapping-drops-a-verdict",
             probs != [] and any("override" in p and "mapping" in p for p in probs),
             f"fired: {probs[:1]}")

    # V8 — the whole mapping block emptied: must fail closed (every live verdict unmapped),
    # never degrade to a silent pass because there was nothing left to iterate over.
    with tempfile.TemporaryDirectory() as td:
        root = _corpus(Path(td), mutate_table=lambda t: re.sub(
            r"```verdict-mapping\n.*?```", "```verdict-mapping\n```", t, flags=re.DOTALL))
        probs = ch.check_verdict_vocab(root)
        case("V8-mapping-block-emptied",
             probs != [] and any("absent from" in p and "mapping" in p for p in probs),
             f"fired: {probs[:1]}")

    ok = sum(1 for _, o, _ in RESULTS if o)
    print(f"\n{ok}/{len(RESULTS)} mutation cases passed")
    return 0 if ok == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
