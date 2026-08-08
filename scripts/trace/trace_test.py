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

#: T10 runs the REAL session_gate, whose git deadlines are wall-clock ceilings sized for one
#: interactive session start on an idle machine. On a loaded one `git rev-parse --show-toplevel`
#: misses its 5s deadline, `_repo_root()` returns None, the gate exits 0 printing NOTHING and
#: emitting no trace row — and T10 goes red on an unchanged tree (measured 2026-08-05: 3 RED in 18
#: under campaign load). Same knob and same reason as evaluator_tripwire_test.py; session_gate
#: clamps it to a floor of 1.0, so this can only ever ask the gate to wait LONGER. Scale this
#: file's own subprocess ceiling by the same factor or the flake just migrates here.
#: Record: an internal council record (away-queue rank 43).
DEADLINE_SCALE = 12
os.environ["AOL_GIT_DEADLINE_SCALE"] = str(DEADLINE_SCALE)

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
                       capture_output=True, text=True, timeout=60 * DEADLINE_SCALE)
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

    # ── T12-T19: PROVENANCE (away-queue rank 31, ADR 0012 Amendment 1) ───────────────────────
    # The retro's arming condition is "≥3 months of REAL rows", and until these fields existed the
    # word doing all the work was in a unit the stream could not report: 140 of 246 July rows were
    # ONE suite run twice, and nothing on a row said so. These cases pin the three properties the
    # queue entry demanded — a fixture adds no rows, a real row is distinguishable BY A FIELD, and
    # the count is printable — plus the one the DEFECT demanded, which is that none of it depends
    # on anybody remembering to set an env var.
    def _emit_in(argv0: str, env_extra: dict, **fields) -> dict:
        """Emit one row from a CHILD process whose argv[0] is `argv0`, and return the row.

        A child, and a named one, because `_origin()` reads sys.argv[0] and the module-level
        export runs at import — neither is observable from inside this already-running suite.

        AOL_TRACE_ORIGIN is stripped from the inherited environment unless a case asks for it. THIS
        SUITE IS ITSELF A SUITE: importing trace.py here exported `fixture` into our own os.environ,
        so a naive copy made every child a fixture and T12 could never see the production default.
        That is the mechanism working, not a bug — it is pinned as its own case (T12b) rather than
        left as a confound in every other one.
        """
        with tempfile.TemporaryDirectory() as td:
            sink, script = Path(td) / "sink", Path(td) / argv0
            script.write_text(
                "import importlib.util, sys, json\n"
                f"spec = importlib.util.spec_from_file_location('t', {str(REPO / 'scripts' / 'trace' / 'trace.py')!r})\n"
                "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
                f"m.emit('gen_ai.chat', **{fields!r})\n")
            env = {**os.environ, "LEARNING_DATA_DIR": str(sink)}
            env.pop("AOL_TRACE", None)
            env.pop("AOL_TRACE_ORIGIN", None)
            env.update(env_extra)
            subprocess.run([sys.executable, str(script)], env=env, capture_output=True, timeout=60)
            rows = [json.loads(ln) for p in sorted((sink / "Traces").glob("*.jsonl"))
                    for ln in p.read_text().splitlines()] if (sink / "Traces").is_dir() else []
            return rows[0] if rows else {}

    row = _emit_in("worker.py", {}, model="m")
    case("T12-provenance-stamped",
         row.get("aol.run.origin") == "real" and len(str(row.get("aol.run.id", ""))) == 12,
         f"origin={row.get('aol.run.origin')!r} id={row.get('aol.run.id')!r}")

    # THE CASE THAT MAKES THIS MECHANISM RATHER THAN MEMORY. No env var is set; the only signal is
    # the entry point's NAME. Measured 2026-08-05: 3 of 22 suites emitted without setting the
    # kill-switch, and one of the three had never been named in any review record.
    row = _emit_in("something_test.py", {}, model="m")
    case("T13-suite-entry-point-is-fixture-without-being-told",
         row.get("aol.run.origin") == "fixture", f"origin={row.get('aol.run.origin')!r}")

    # T12b — THE HALF argv[0] CANNOT SEE, tested end to end rather than by setting the variable
    # ourselves. A suite shells out to production scripts constantly (session_gate, verify.py, the
    # bus); those children have innocent argv[0]s and would emit `real` from inside a fixture run.
    # trace.py exports its verdict at import so they inherit it. Two real processes here — a
    # parent NAMED like a suite that merely imports trace, and a child named like production that
    # does the emitting — because a case that passes AOL_TRACE_ORIGIN in by hand would be testing
    # precedence rule 1 and calling it inheritance.
    # This property is also why _emit_in strips the variable: it was silently making every other
    # provenance case pass, which is the shape of a control nobody is actually testing (it is what
    # T12 caught when it was first written).
    with tempfile.TemporaryDirectory() as td:
        sink = Path(td) / "sink"
        loader = (f"import importlib.util, sys\n"
                  f"spec = importlib.util.spec_from_file_location('t', "
                  f"{str(REPO / 'scripts' / 'trace' / 'trace.py')!r})\n"
                  f"m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n")
        (Path(td) / "worker.py").write_text(loader + "m.emit('gen_ai.chat', model='child')\n")
        (Path(td) / "parent_test.py").write_text(
            loader + "import subprocess, sys, os\n"
            f"subprocess.run([sys.executable, {str(Path(td) / 'worker.py')!r}], env=os.environ)\n")
        env = {**os.environ, "LEARNING_DATA_DIR": str(sink)}
        env.pop("AOL_TRACE", None)
        env.pop("AOL_TRACE_ORIGIN", None)
        subprocess.run([sys.executable, str(Path(td) / "parent_test.py")],
                       env=env, capture_output=True, timeout=60)
        rows = [json.loads(ln) for p in sorted((sink / "Traces").glob("*.jsonl"))
                for ln in p.read_text().splitlines()] if (sink / "Traces").is_dir() else []
        child = [r for r in rows if r.get("aol.model") == "child" or r.get("gen_ai.request.model") == "child"]
        case("T12b-children-of-a-suite-inherit-fixture",
             bool(child) and all(r.get("aol.run.origin") == "fixture" for r in child),
             f"{len(child)} child row(s): "
             f"{[r.get('aol.run.origin') for r in child] or 'NONE EMITTED'}")

    # An explicit statement outranks the inference, in BOTH directions — otherwise trace_test could
    # never produce a `real` row to test with, and a production script named test_something.py
    # would be permanently uncountable with no way to say so.
    row = _emit_in("something_test.py", {"AOL_TRACE_ORIGIN": "real"}, model="m")
    case("T14-explicit-real-overrides-the-inference",
         row.get("aol.run.origin") == "real", f"origin={row.get('aol.run.origin')!r}")

    # A TYPO MUST NOT INFLATE THE CORPUS. Only the exact string 'real' means real; anything else
    # lands on the side that under-counts. Under-counting delays the retro, which is visible;
    # over-counting arms it over fixtures, which is not.
    row = _emit_in("worker.py", {"AOL_TRACE_ORIGIN": "rael"}, model="m")
    case("T15-typo-falls-to-fixture-not-real",
         row.get("aol.run.origin") == "fixture", f"origin={row.get('aol.run.origin')!r}")

    # UNFORGEABLE BY THE CALLER: emit() passes any aol.* key through verbatim, so provenance is
    # stamped AFTER the caller's fields. A fixture that could relabel itself is the whole defect
    # with one extra step.
    row = _emit_in("something_test.py", {}, model="m", **{"aol.run.origin": "real"})
    case("T16-caller-cannot-relabel-itself-real",
         row.get("aol.run.origin") == "fixture", f"origin={row.get('aol.run.origin')!r}")

    # T17 — THE CENSUS, three states kept apart. `unmarked` is not folded into either other bucket:
    # "we do not know" is a different fact from "we know it was a fixture" (FC-006), and ADR 0012
    # Amendment 1 ruled pre-provenance rows do not carry over. A corrupt line is a fourth state and
    # must not silently shrink a count.
    with tempfile.TemporaryDirectory() as td:
        d = Path(td) / "Traces"
        d.mkdir(parents=True)
        (d / "2026-08.jsonl").write_text("\n".join([
            json.dumps({"ts": "2026-08-05T00:00:00+00:00", "aol.run.origin": "real", "aol.run.id": "a"}),
            json.dumps({"ts": "2026-08-06T00:00:00+00:00", "aol.run.origin": "real", "aol.run.id": "a"}),
            json.dumps({"ts": "2026-08-06T00:00:00+00:00", "aol.run.origin": "real", "aol.run.id": "b"}),
            json.dumps({"ts": "2026-08-06T00:00:00+00:00", "aol.run.origin": "fixture", "aol.run.id": "c"}),
            json.dumps({"ts": "2026-07-01T00:00:00+00:00"}),          # pre-provenance
            "{not json at all",                                        # corrupt
        ]) + "\n")
        tr = load_trace()
        c = tr.corpus_census(d)
        case("T17-census-counts-three-states-plus-corruption",
             (c["real"], c["fixture"], c["unmarked"], c["unreadable"]) == (3, 1, 1, 1)
             and c["runs_real"] == 2 and c["days_real"] == 2,
             f"real={c['real']} fixture={c['fixture']} unmarked={c['unmarked']} "
             f"unreadable={c['unreadable']} runs_real={c['runs_real']} days_real={c['days_real']}")

    # T18 — RUNS, NOT ROWS. The founding measurement was 140 rows that were two runs; a census that
    # could only count rows would report the same flattering number the amendment was written about.
    case("T18-runs-are-counted-separately-from-rows",
         c["real"] == 3 and c["runs_real"] == 2,
         f"3 real rows across {c['runs_real']} run(s) — a row count would have said 3")

    # T19 — THE THREE MEASURED EMITTERS STAY SWITCHED OFF. Static, and deliberately so: this is the
    # regression guard for the specific fix, and it goes red the moment someone deletes a line.
    # The general guard is T13, which needs nobody to maintain a list.
    unswitched = [rel for rel in ("scripts/bus/test_core.py", "scripts/qas/verify_test.py",
                                  "scripts/qas/run_suites_test.py")
                  if 'os.environ["AOL_TRACE"] = "0"' not in (REPO / rel).read_text(encoding="utf-8")]
    case("T19-measured-emitters-still-set-the-kill-switch",
         not unswitched, "; ".join(unswitched) or "all three still set AOL_TRACE=0")

    ok = sum(1 for _, o, _ in RESULTS if o)
    print(f"\n{ok}/{len(RESULTS)} mutation cases passed")
    return 0 if ok == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
