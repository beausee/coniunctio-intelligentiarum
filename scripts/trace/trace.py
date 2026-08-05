#!/usr/bin/env python3
"""trace.py — one structured line per AI event, at the capture points that already exist.

WHAT (ADR 0009 Phase 3, D23 — the owner's amendment: adapt what we have, no new database)
  A single append-only JSONL stream of METADATA about AI calls and harness verdicts: who ran,
  which model, how many tokens, how long, what verdict. This is the raw material the field's
  harness-evolution work mines (AHE 2604.25850; Meta-Harness) and the corpus our future monthly
  harness retro reads. Field names follow the OpenTelemetry GenAI semantic conventions
  (`gen_ai.*`) so we never invent a schema; our own dimensions live under `aol.*`.

WHERE
  $LEARNING_DATA_DIR/Traces/YYYY-MM.jsonl  (the existing learning vault — monthly shards, outside
  git so an unbounded operational stream never bloats the repo). Fallback when the vault is not
  wired: docs/status/traces/YYYY-MM.jsonl — gitignored here by owner ruling 2026-07-29, on the
  same reasoning as the primary path (unbounded stream, read from disk not from history). A
  project inheriting this template may rule otherwise; the ignore entry is the one place to change.
  Deliberately NOT RAG-indexed: traces are rows to aggregate, not prose to recall.

PRIVACY / SECRETS (by construction, not by discipline — mutation-tested)
  emit() REFUSES content: any key whose name contains prompt/content/message/text/body is DROPPED
  before writing. Traces carry counts, names, durations and verdicts — never what was said. This
  keeps the stream clean of secrets and personal data at the type level (same posture as the
  gates' "verdict + counts + pattern NAMES only" logging rule).

KILL-SWITCH
  AOL_TRACE=0 in the environment disables emission entirely (test suites and bulk maintenance
  runs use it so the corpus stays real work, not fixtures).

FAIL-OPEN, SILENT-BY-DEFAULT
  A broken tracer must never break the traced tool: emit() never raises. It warns to stderr ONCE
  per process on the first failure, then stays quiet. (Observability is a seatbelt, not a wall —
  same asymmetry as the harness gates.) Do not "fix" this by letting exceptions escape.

USAGE
    from trace import emit           # scripts/trace on sys.path, or spec-load by file
    emit("gen_ai.chat", model="qwen3-coder", role="reviewer",
         input_tokens=1200, output_tokens_=340, duration_ms=8100, ok=True)
  Canonical keys get mapped to OTel names (model -> gen_ai.request.model, input_tokens ->
  gen_ai.usage.input_tokens, ...); unknown keys land under aol.<key>. Timestamps are added here.

Keep in sync with: scripts/qas/verify.py
(aol.qas.verify), scripts/bus/core.py (aol.bus.send), scripts/commons/core.py
(aol.commons.query / aol.commons.write), scripts/harness-gates/verification_gate.py `_log()`
(aol.gate.verdict — the shared wire point for the commit/push/legacy gates),
scripts/harness-gates/session_gate.py (aol.session.start — banner facts),
scripts/local-llm/local_llm.py (gen_ai.chat — per cook call, model SLOT names only, never ids).
Mutation tests: scripts/trace/trace_test.py.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

#: Schema version stamped on EVERY row (ADR 0012 §2). Pinned because the OTel GenAI conventions
#: we borrow names from are pre-stable — names can still change — and the future retro consumer
#: must be able to REFUSE an unknown version loudly rather than misread it. Bump this when a
#: field's meaning (not just its presence) changes. The refusing consumer is deliberately future
#: work (the retro, away-queue rank 6): only the producer side ships now.
SCHEMA_VERSION = "1"

# Key-name fragments that mean CONTENT — dropped, never written (privacy by construction).
_CONTENT_FRAGMENTS = ("prompt", "content", "message", "text", "body")

# Canonical short names -> OTel GenAI attribute names (v1.42 GenAI conventions).
_OTEL_MAP = {
    "model": "gen_ai.request.model",
    "input_tokens": "gen_ai.usage.input_tokens",
    "output_tokens": "gen_ai.usage.output_tokens",
    "provider": "gen_ai.provider.name",
}

_warned = False  # one stderr warning per process, then silence (fail-open contract)


def _trace_dir() -> Path:
    """The existing learning vault when wired, else a repo-local fallback."""
    v = os.environ.get("LEARNING_DATA_DIR", "")
    if v and not v.startswith("["):  # unfilled template token = not wired
        return Path(v) / "Traces"
    return Path(__file__).resolve().parents[2] / "docs" / "status" / "traces"


def emit(operation: str, **fields) -> bool:
    """Append one metadata line for `operation`. Returns True on write, False on any failure —
    and NEVER raises (see FAIL-OPEN above). Content-named keys are silently dropped."""
    global _warned
    if os.environ.get("AOL_TRACE") == "0":
        return False  # explicit kill-switch (tests, bulk maintenance runs)
    try:
        row: dict = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "gen_ai.operation.name": operation,
            "aol.schema_version": SCHEMA_VERSION,
        }
        for k, v in fields.items():
            k = k.rstrip("_")  # allow output_tokens_ style collision-avoidance in callers
            if any(f in k.lower() for f in _CONTENT_FRAGMENTS):
                continue  # content never enters the stream
            row[_OTEL_MAP.get(k, k if k.startswith(("gen_ai.", "aol.")) else f"aol.{k}")] = v
        d = _trace_dir()
        d.mkdir(parents=True, exist_ok=True)
        shard = d / (datetime.now(timezone.utc).strftime("%Y-%m") + ".jsonl")
        with shard.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        return True
    except Exception as e:
        if not _warned:
            _warned = True
            print(f"[trace] disabled for this process: {e}", file=sys.stderr)
        return False
