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
  T6  instrumented callers stay importable: bus core, commons core, verify, the gates and the
      relay all parse and carry their event wiring (the wiring cannot have broken a module load)
  T7  every row carries aol.schema_version == SCHEMA_VERSION (ADR 0012 — pinned at "1")
  T8  each ADR-0012 producer payload (gate verdict / session banner / cook call) passes the
      privacy filter intact AND a planted content-named key in it is DROPPED
  T9  LIVE gate producer: the real verification_gate.py run against a fixture repo writes an
      aol.gate.verdict row with schema_version — the emission HAPPENS, not just parses
  T10 LIVE session producer: the real session_gate.py writes an aol.session.start row whose
      banner facts (tripwire state, gate health) are metadata keywords, not prose
  T11 kill-switch on the NEW paths: the same T9 fixture under AOL_TRACE=0 writes nothing
"""
from __future__ import annotations

import ast
import importlib.util
import json
import os
import subprocess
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

    # T6 — instrumented callers still parse and carry their entry points + event wiring.
    # (entry-point needle, wiring needle): the second proves the emission call is still present —
    # verify.py inlines its loader, so its wiring needle is the event name, not `_trace_emit`.
    checks = {
        "scripts/bus/core.py": ("def send_message", "_trace_emit"),
        "scripts/commons/core.py": ("def write", "_trace_emit"),
        "scripts/qas/verify.py": ("def main", "aol.qas.verify"),
        # The ADR 0012 producers (this instrumentation phase):
        "scripts/harness-gates/verification_gate.py": ("def _log", "aol.gate.verdict"),
        "scripts/harness-gates/session_gate.py": ("def main", "aol.session.start"),
        # The canonical harness also instruments a local-model relay, which is not part of
        # this distribution. Five producers ship and all five are checked here.
    }
    bad = []
    for rel, (needle, wiring) in checks.items():
        src = (REPO / rel).read_text()
        try:
            ast.parse(src)
        except SyntaxError:
            bad.append(rel + " (syntax)")
            continue
        if needle not in src or wiring not in src:
            bad.append(rel + " (wiring missing)")
    case("T6-callers-intact", not bad, "; ".join(bad) or "all instrumented files parse + wired")

    # T7 — schema_version pinned and stamped on every row (ADR 0012 §2)
    with tempfile.TemporaryDirectory() as td:
        os.environ["LEARNING_DATA_DIR"] = td
        os.environ.pop("AOL_TRACE", None)
        tr = load_trace()
        tr.emit("gen_ai.chat", model="m")
        shard = Path(td) / "Traces" / (datetime.now(timezone.utc).strftime("%Y-%m") + ".jsonl")
        row = json.loads(shard.read_text().strip()) if shard.is_file() else {}
        case("T7-schema-version",
             tr.SCHEMA_VERSION == "1" and row.get("aol.schema_version") == tr.SCHEMA_VERSION,
             f"SCHEMA_VERSION={getattr(tr, 'SCHEMA_VERSION', None)!r}, "
             f"row={row.get('aol.schema_version')!r}")

    # T8 — each new producer's payload SHAPE survives the privacy filter, and a planted
    # content-named key in the same payload is dropped. These mirror the exact field sets the
    # producers send (keep in sync with verification_gate._log, session_gate.main, local_llm.main).
    producer_payloads = [
        ("aol.gate.verdict",
         dict(gate="commit", verdict="BLOCKED", detail=r"(^|/)\.env$"),
         dict(commit_message="LEAKED-MSG")),
        ("aol.session.start",
         dict(enabled=True, tripwire="diverged", tripwire_diverged=2, tripwire_reference="manifest",
              manifest_age_days=3, gate_health="alive", gate_checks=12, gate_blocked=1),
         dict(banner_text="LEAKED-BANNER")),
        ("gen_ai.chat",
         dict(role="reviewer", model_slot="reasoner_plus", fallback=False, duration_ms=8100,
              ok=True, input_tokens=1200, output_tokens=340),
         dict(prompt="LEAKED-PROMPT")),
    ]
    with tempfile.TemporaryDirectory() as td:
        os.environ["LEARNING_DATA_DIR"] = td
        tr = load_trace()
        bad = []
        for op, meta, planted in producer_payloads:
            tr.emit(op, **meta, **planted)
        blob = "".join(p.read_text() for p in (Path(td) / "Traces").glob("*.jsonl"))
        rows = [json.loads(ln) for ln in blob.splitlines()]
        for (op, meta, planted), row in zip(producer_payloads, rows):
            for k in meta:  # every metadata field survives, under its aol.* / mapped name
                if not any(key.endswith(k) for key in row):
                    bad.append(f"{op}: metadata key {k} missing")
            for v in planted.values():  # planted content never lands
                if v in blob:
                    bad.append(f"{op}: planted content {v!r} LEAKED")
        case("T8-producer-payloads-filtered", not bad, "; ".join(bad) or
             "all 3 producer shapes pass, all planted content dropped")

    # T9 + T11 — the gate producer REALLY emits (and the kill-switch really silences it).
    # A fixture repo with the gate config but WITHOUT the commit-msg hook drives the legacy
    # PreToolUse path in the real verification_gate.py — its _log() is the shared wire point,
    # so one row here proves the aol.gate.verdict wiring for all three gate producers.
    gate = REPO / "scripts" / "harness-gates" / "verification_gate.py"
    with tempfile.TemporaryDirectory() as td:
        repo, sink = Path(td) / "repo", Path(td) / "sink"
        (repo / ".claude").mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True, capture_output=True)
        (repo / ".claude" / "harness-gates.json").write_text(json.dumps({"enabled": True}))
        (repo / "notes.txt").write_text("docs\n")
        subprocess.run(["git", "add", "notes.txt"], cwd=repo, check=True, capture_output=True)
        payload = json.dumps({"tool_name": "Bash",
                              "tool_input": {"command": 'git commit -m "docs"'}})
        env = {**os.environ, "LEARNING_DATA_DIR": str(sink)}
        env.pop("AOL_TRACE", None)
        subprocess.run([sys.executable, str(gate)], input=payload, text=True,
                       cwd=repo, env=env, capture_output=True)
        rows = [json.loads(ln) for p in sorted((sink / "Traces").glob("*.jsonl"))
                for ln in p.read_text().splitlines()] if (sink / "Traces").is_dir() else []
        hit = [r for r in rows if r.get("gen_ai.operation.name") == "aol.gate.verdict"]
        case("T9-live-gate-emission",
             bool(hit) and hit[0].get("aol.schema_version") == "1"
             and hit[0].get("aol.verdict") == "pass" and hit[0].get("aol.gate") == "pretooluse",
             f"rows={len(rows)}, first={hit[0] if hit else None}")

        env["AOL_TRACE"] = "0"
        subprocess.run([sys.executable, str(gate)], input=payload, text=True,
                       cwd=repo, env=env, capture_output=True)
        rows2 = [ln for p in sorted((sink / "Traces").glob("*.jsonl"))
                 for ln in p.read_text().splitlines()] if (sink / "Traces").is_dir() else []
        case("T11-kill-switch-on-new-path", len(rows2) == len(rows),
             f"rows grew {len(rows)} -> {len(rows2)} under AOL_TRACE=0")

    # T10 — the session producer REALLY emits banner FACTS (keywords + counts, never prose).
    session = REPO / "scripts" / "harness-gates" / "session_gate.py"
    with tempfile.TemporaryDirectory() as td:
        repo, sink, home = Path(td) / "repo", Path(td) / "sink", Path(td) / "home"
        (repo / ".claude").mkdir(parents=True)
        home.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True, capture_output=True)
        (repo / ".claude" / "harness-gates.json").write_text(json.dumps({"enabled": True}))
        env = {**os.environ, "LEARNING_DATA_DIR": str(sink), "HOME": str(home)}
        env.pop("AOL_TRACE", None)
        subprocess.run([sys.executable, str(session)], cwd=repo, env=env,
                       capture_output=True, text=True, timeout=60)
        rows = [json.loads(ln) for p in sorted((sink / "Traces").glob("*.jsonl"))
                for ln in p.read_text().splitlines()] if (sink / "Traces").is_dir() else []
        hit = [r for r in rows if r.get("gen_ai.operation.name") == "aol.session.start"]
        # This fixture has a config but no rule-owners.json and no hook wiring, so the honest
        # facts are: enabled, tripwire not-configured, gate health down.
        case("T10-live-session-emission",
             bool(hit) and hit[0].get("aol.enabled") is True
             and hit[0].get("aol.tripwire") == "not-configured"
             and hit[0].get("aol.gate_health") == "down"
             and hit[0].get("aol.schema_version") == "1",
             f"row={hit[0] if hit else None}")

    ok = sum(1 for _, o, _ in RESULTS if o)
    print(f"\n{ok}/{len(RESULTS)} mutation cases passed")
    return 0 if ok == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
