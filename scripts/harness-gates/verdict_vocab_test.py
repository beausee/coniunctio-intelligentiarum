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
"""
from __future__ import annotations

import importlib.util
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
HG_DIR = REPO / "scripts" / "harness-gates"
CORPUS_FILES = ("verification_gate.py", "session_gate.py", "commit_gate.py", "push_gate.py")

spec = importlib.util.spec_from_file_location("check_harness", REPO / "scripts" / "check-harness.py")
ch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ch)

RESULTS: list[tuple[str, bool, str]] = []


def _corpus(tmp: Path,
            mutate_session_gate: Callable[[str], str] | None = None,
            mutate_producer: tuple[str, str] | None = None) -> Path:
    """Copy scripts/harness-gates/'s real .py files into `tmp`, optionally mutated. Returns `tmp`
    (the fake repo root check_verdict_vocab() should be pointed at).

    mutate_session_gate: applied to the COPIED session_gate.py text before writing it out.
    mutate_producer: (filename, extra_line) appended to that copied producer file — simulates a
    future producer that logs a verdict without going through the V_* constants. The copy is never
    imported or executed, only regex-scanned as text, so it need not stay valid Python.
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

    ok = sum(1 for _, o, _ in RESULTS if o)
    print(f"\n{ok}/{len(RESULTS)} mutation cases passed")
    return 0 if ok == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
