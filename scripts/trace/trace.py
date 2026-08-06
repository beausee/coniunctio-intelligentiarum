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

PROVENANCE (away-queue rank 31, ADR 0012 Amendment 1 — and the kill-switch was not enough)
  Every row carries `aol.run.origin` (real | fixture) and `aol.run.id` (one id per process). The
  arming condition for the future retro is "≥3 months of REAL rows", and until this landed the
  qualifier doing all the work was expressed in a unit the stream could not report: MEASURED
  2026-08-01, 140 of 246 July rows were one suite run twice, and nothing on a row said so.
  The kill-switch is opt-IN and was therefore forgotten — MEASURED 2026-08-05 by running all 22
  suites against a redirected sink, THREE emitted without setting it (scripts/bus/test_core.py at
  70 rows, which is exactly the 70+70 above; scripts/qas/verify_test.py at 23; and
  scripts/qas/run_suites_test.py at 1, which no review record had ever named). Marking the known
  three is the fix for today; `_origin()` is the fix for the class — a row emitted from an entry
  point NAMED like a suite is stamped `fixture` whether or not anyone remembered, and the marking
  is exported so the suite's child processes inherit it. Counting is `trace.py --count`, which
  reports real / fixture / unmarked as THREE states (an unmarked row predates provenance and is
  not evidence of anything — FC-006).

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
import secrets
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

#: One id per PROCESS, stamped on every row it emits. WHY IT MATTERS MORE THAN THE ROW COUNT: the
#: defect that produced this field was 140 rows that looked like activity and were two runs of one
#: suite. A retro that counts rows is counting how chatty a producer is; a retro that counts
#: DISTINCT RUN IDS is counting how often the system actually did something. `secrets` rather than
#: a timestamp so two runs starting in the same second are still two runs.
RUN_ID = secrets.token_hex(6)

#: Filename shapes that mean "this process IS a test suite". Kept in sync with the suite discovery
#: in .claude/qas-verify.json's `//validation` note (`find scripts -name '*_test.py' -o -name
#: 'test_*.py'`) — one convention, two readers.
_SUITE_NAME_SHAPES = ("_test.py", "test_")


def _entry_is_a_suite() -> bool:
    """Does THIS process's entry point look like a test suite?

    The honest limitation, stated rather than implied: this reads `sys.argv[0]`, so it sees the
    suite itself and not a production script the suite spawns. That is why _origin() EXPORTS its
    verdict into the environment (below) — the child inherits the marking even though its own
    argv[0] is innocent. A suite invoked as `python3 -m unittest` is not caught by name; that path
    is covered by the runner, which sets AOL_TRACE=0 for every child it launches.
    """
    name = Path(sys.argv[0]).name if sys.argv and sys.argv[0] else ""
    return name.endswith(_SUITE_NAME_SHAPES[0]) or name.startswith(_SUITE_NAME_SHAPES[1])


def _origin() -> str:
    """'real' or 'fixture' for this process — MECHANISM, not a thing anyone must remember.

    Precedence, and the direction of each default is deliberate:
      1. AOL_TRACE_ORIGIN set        — an explicit statement wins. Only the exact string 'real'
                                       means real; ANY other value means fixture, so a typo lands
                                       on the side that under-counts rather than the side that
                                       inflates the corpus the retro arms on.
      2. entry point named like a    — fixture. This is the half that cannot be forgotten, and it
         suite                         exists because the opt-in kill-switch WAS forgotten by three
                                       of 22 suites (see PROVENANCE in the module docstring).
      3. otherwise                   — real. Ordinary production work is the common case and must
                                       not need a ceremony to be counted.
    """
    v = (os.environ.get("AOL_TRACE_ORIGIN") or "").strip().lower()
    if v:
        return "real" if v == "real" else "fixture"
    return "fixture" if _entry_is_a_suite() else "real"


# Export the verdict so CHILD processes inherit it. A suite that shells out to a production script
# (session_gate, verify.py, the bus) would otherwise have its children emit `real` rows from a
# fixture run — the exact pollution this field exists to make visible. setdefault, never overwrite:
# an explicit AOL_TRACE_ORIGIN from the caller outranks this inference.
if _entry_is_a_suite():
    os.environ.setdefault("AOL_TRACE_ORIGIN", "fixture")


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
        # PROVENANCE IS STAMPED LAST, ON PURPOSE — after the caller's fields, so it OVERWRITES
        # rather than being overwritten. A caller may pass any `aol.*` key it likes (the loop above
        # passes such keys through verbatim), so writing these first would let a fixture relabel
        # itself `real`. That is the whole defect with one extra step, and the retro's arming
        # condition rests on this field.
        row["aol.run.id"] = RUN_ID
        row["aol.run.origin"] = _origin()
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


def corpus_census(directory: Path | None = None) -> dict:
    """Count the stream by PROVENANCE — the number ADR 0012 §3's arming condition needs.

    Returns rows and DISTINCT RUNS per origin, plus the span of dates covered by real rows, plus
    the three-state breakdown the honest-reporting rule requires:

      real      — emitted by ordinary work
      fixture   — emitted by a suite (declared, or inferred from the entry point)
      unmarked  — PREDATES provenance. Deliberately its own bucket and never folded into either
                  other one: 'we do not know' is a different fact from 'we know it was a fixture',
                  and collapsing them is FC-006 (not-set, empty and broken rendering alike). ADR
                  0012 Amendment 1 ruled these rows do not carry over; this is what "do not carry
                  over" looks like when you have to print it.

    `unreadable` counts lines that are not JSON, so a corrupt shard cannot silently shrink a count.
    """
    d = directory or _trace_dir()
    out = {"real": 0, "fixture": 0, "unmarked": 0, "unreadable": 0,
           "runs_real": set(), "runs_fixture": set(), "days_real": set(), "shards": 0}
    if not d.is_dir():
        return {**out, "runs_real": 0, "runs_fixture": 0, "days_real": 0, "wired": False}
    for shard in sorted(d.glob("*.jsonl")):
        out["shards"] += 1
        for line in shard.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except Exception:
                out["unreadable"] += 1
                continue
            origin = r.get("aol.run.origin")
            if origin not in ("real", "fixture"):
                out["unmarked"] += 1
                continue
            out[origin] += 1
            rid = r.get("aol.run.id")
            if rid:
                out[f"runs_{origin}"].add(rid)
            if origin == "real" and isinstance(r.get("ts"), str):
                out["days_real"].add(r["ts"][:10])
    return {**out, "runs_real": len(out["runs_real"]), "runs_fixture": len(out["runs_fixture"]),
            "days_real": len(out["days_real"]), "wired": True}


def _main(argv: list[str]) -> int:
    """`trace.py --count [--json] [--dir PATH]` — the printable census. No other subcommands: this
    module is a producer, and giving it a reader beyond counting would make it two things."""
    if "--count" not in argv:
        print(__doc__.strip().splitlines()[0], file=sys.stderr)
        print("usage: trace.py --count [--json] [--dir PATH]", file=sys.stderr)
        return 2
    d = Path(argv[argv.index("--dir") + 1]) if "--dir" in argv else _trace_dir()
    c = corpus_census(d)
    if "--json" in argv:
        print(json.dumps(c, indent=2))
        return 0
    if not c["wired"]:
        print(f"trace corpus: NOT PRESENT at {d} — no rows have ever been written here.")
        return 0
    print(f"trace corpus: {d}  ({c['shards']} shard(s))")
    print(f"  real      {c['real']:6d} rows   {c['runs_real']:4d} distinct run(s)   "
          f"{c['days_real']:3d} day(s) covered")
    print(f"  fixture   {c['fixture']:6d} rows   {c['runs_fixture']:4d} distinct run(s)")
    print(f"  unmarked  {c['unmarked']:6d} rows   (predates provenance — ADR 0012 Amendment 1: "
          f"these do NOT carry over)")
    if c["unreadable"]:
        print(f"  UNREADABLE {c['unreadable']:5d} line(s) — a corrupt shard, not an empty one")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
