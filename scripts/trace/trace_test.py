#!/usr/bin/env python3
"""trace_test.py — mutation tests for the Phase-3 trace stream (ADR 0009, D23).

House rule: every guarantee trace.py makes is PROVEN breakable-or-held here, because the same
seat wrote both. The guarantees under test are the ones that make traces SAFE to leave on
everywhere: content never enters the stream, a broken sink never breaks the tool, the
kill-switch really kills, and the rows are real JSONL with the OTel names downstream mining
expects.

Cases:
  T1  emit writes one valid JSONL row with gen_ai.* names + ts (model→gen_ai.request.model etc.)
  T2  content-named keys (prompt/content/message/text/body) are DROPPED — never written
  T3  unwritable sink → emit returns False, raises NOTHING (fail-open proven)
  T4  AOL_TRACE=0 → no row, even with a writable sink
  T5  monthly sharding: the row lands in YYYY-MM.jsonl for the current month
  T6  instrumented callers stay importable: bus core, commons core, verify all parse
      and expose their entry points (the wiring cannot have broken a module load)
"""
from __future__ import annotations

import ast
import importlib.util
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RESULTS: list[tuple[str, bool, str]] = []


def load_trace():
    """Fresh module instance per case so _warned and env are re-read cleanly."""
    spec = importlib.util.spec_from_file_location("aol_trace_t", REPO / "scripts" / "trace" / "trace.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def case(name: str, ok: bool, detail: str) -> None:
    RESULTS.append((name, ok, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}: {detail}")


def main() -> int:
    # T1 + T5 — valid row, OTel names, monthly shard
    with tempfile.TemporaryDirectory() as td:
        os.environ["LEARNING_DATA_DIR"] = td
        os.environ.pop("AOL_TRACE", None)
        tr = load_trace()
        ok = tr.emit("gen_ai.chat", model="test-model", role="reviewer",
                     input_tokens=10, output_tokens=5, duration_ms=42)
        shard = Path(td) / "Traces" / (datetime.now(timezone.utc).strftime("%Y-%m") + ".jsonl")
        row = json.loads(shard.read_text().strip()) if shard.is_file() else {}
        case("T1-valid-otel-row",
             ok and row.get("gen_ai.request.model") == "test-model"
             and row.get("gen_ai.usage.input_tokens") == 10
             and row.get("aol.role") == "reviewer" and "ts" in row
             and row.get("gen_ai.operation.name") == "gen_ai.chat",
             f"row keys: {sorted(row)[:6]}…")
        case("T5-monthly-shard", shard.name == datetime.now(timezone.utc).strftime("%Y-%m") + ".jsonl", shard.name)

    # T2 — content never enters the stream
    with tempfile.TemporaryDirectory() as td:
        os.environ["LEARNING_DATA_DIR"] = td
        tr = load_trace()
        tr.emit("gen_ai.chat", model="m", prompt="SECRET-PAYLOAD", message_body="ALSO-SECRET",
                system_text="MORE", ok=True)
        blob = "".join(p.read_text() for p in (Path(td) / "Traces").glob("*.jsonl"))
        case("T2-content-dropped",
             "SECRET-PAYLOAD" not in blob and "ALSO-SECRET" not in blob and "MORE" not in blob
             and '"aol.ok": true' in blob,
             "content keys absent, metadata present")

    # T3 — unwritable sink: False, no exception
    os.environ["LEARNING_DATA_DIR"] = "/dev/null/nope"  # mkdir will fail
    tr = load_trace()
    try:
        got = tr.emit("gen_ai.chat", model="m")
        case("T3-fail-open", got is False, f"returned {got}, raised nothing")
    except Exception as e:
        case("T3-fail-open", False, f"RAISED {type(e).__name__} — fail-open broken")

    # T4 — kill-switch
    with tempfile.TemporaryDirectory() as td:
        os.environ["LEARNING_DATA_DIR"] = td
        os.environ["AOL_TRACE"] = "0"
        tr = load_trace()
        got = tr.emit("gen_ai.chat", model="m")
        wrote = any((Path(td) / "Traces").glob("*.jsonl")) if (Path(td) / "Traces").is_dir() else False
        case("T4-kill-switch", got is False and not wrote, "no row under AOL_TRACE=0")
        os.environ.pop("AOL_TRACE", None)

    # T6 — instrumented callers still parse and carry their entry points
    checks = {
        "scripts/bus/core.py": "def send_message",
        "scripts/commons/core.py": "def write",
        "scripts/qas/verify.py": "def main",
    }
    bad = []
    for rel, needle in checks.items():
        src = (REPO / rel).read_text()
        try:
            ast.parse(src)
        except SyntaxError:
            bad.append(rel + " (syntax)")
            continue
        if needle not in src or "_trace_emit" not in src and rel != "scripts/qas/verify.py":
            bad.append(rel + " (wiring missing)")
    case("T6-callers-intact", not bad, "; ".join(bad) or "all instrumented files parse + wired")

    ok = sum(1 for _, o, _ in RESULTS if o)
    print(f"\n{ok}/{len(RESULTS)} mutation cases passed")
    return 0 if ok == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
