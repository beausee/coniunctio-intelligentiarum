# Verdict vocabulary — the ONE canonical table (ADR 0013 kernel §1)

**CANONICAL** — registered in `docs/harness/rule-owners.json` (id: `verdict-vocabulary`,
owner: `harness`). Enforced by `check_verdict_vocab()` in `scripts/check-harness.py`,
mutation-tested by `scripts/harness-gates/verdict_vocab_test.py`.

## Why this file exists (FC-003's class, closed across BOTH files)

Two verdict vocabularies live in this harness, written by different producers for different
consumers, and until 2026-07-29 only one of them was under mechanical check:

- the **gate log** vocabulary (`scripts/harness-gates/verification_gate.py`'s `V_*` constants),
  scanned by `check_verdict_vocab()`;
- the **qas verifier** vocabulary (`scripts/qas/verify.py`'s `PASS/FAIL/NEEDS-OWNER/SKIP`),
  scanned by **nothing**.

That gap is exactly FC-003's class (*"a value written by one producer and counted by another
drifts, making real events invisible to the counter"*, `docs/harness/failure-classes.json`), and
it is what sank ADR 0013 as drafted: the draft's handoff enum claimed to "reuse the existing
closed vocabulary" while matching **neither** of the two that exist — a third vocabulary at an
unguarded seam (a withdrawn design note, withdrawal reason #2).

This file is the reconciliation: every producer's vocabulary **as it is**, plus an explicit
mapping. It is a reconciliation of **DECLARATION, not emission** — see the freeze rule below.

## ⚠️ The freeze rule — emitted strings are HISTORY

Every string below is byte-frozen. Consumers exist on both sides:
`session_gate.py:_gate_health()` counts the gate log's exact spellings (including the legacy
`block` still present in log history), the trace stream (`scripts/trace/trace.py`, ADR 0012)
carries both producers' verdicts verbatim, a cross-project adoption suite asserts on the log format,
and verify.py's spellings feed its exit-code contract (0/1/2) that the loop layer terminates on.
The lowercase/uppercase mix in the gate vocabulary is history, not style — **renaming any
emitted string is a breaking change to recorded history and is out of scope here.**

## The producers (the ONE list the checker reads)

A file that emits verdict-shaped strings into the gate log or the trace stream **must** be
listed here, mapped to the vocabulary it emits. `check_verdict_vocab()` reads this block: a
producer added here without a matching vocabulary row FAILS the check, and the two named
producers may never be silently dropped from the list. That is what stops the next producer
from forking the vocabulary invisibly (FC-003's class; also how ADR 0013's draft failed).

```verdict-producers
scripts/harness-gates/verification_gate.py :: gate-log
scripts/harness-gates/commit_gate.py :: gate-log
scripts/harness-gates/push_gate.py :: gate-log
scripts/qas/verify.py :: qas
```

`commit_gate.py` and `push_gate.py` import the `V_*` constants from `verification_gate.py`
(they are writers of the same log, not owners of a vocabulary); `verification_gate.py` is the
defining file for `gate-log`, `verify.py` for `qas`.

## The vocabularies (as they ARE — see the freeze rule)

```verdict-vocabulary
gate-log :: pass | BLOCKED | override | ERROR | FAIL-OPEN | disabled
gate-log-legacy :: block
qas :: PASS | FAIL | NEEDS-OWNER | SKIP
```

| vocabulary | verdict | meaning |
|---|---|---|
| gate-log | `pass` | examined, nothing to answer for (baseline; the watchdog gives it no counter) |
| gate-log | `BLOCKED` | examined, refused — the commit does not land |
| gate-log | `override` | allowed by an explicit `[gate-ok:]` tag — self-satisfiable, so counted |
| gate-log | `ERROR` | the gate itself broke and `fail_closed` refused the commit |
| gate-log | `FAIL-OPEN` | the gate itself broke and let the commit through UNEXAMINED |
| gate-log | `disabled` | gate present but switched off — an opt-out visible to the watchdog |
| gate-log-legacy | `block` | pre-2026-07-26 spelling of `BLOCKED`; exists only in log HISTORY; no producer writes it; `_gate_health()` must keep counting it |
| qas | `PASS` | every mechanical Definition-of-Done check green, nothing left for the owner (exit 0) |
| qas | `FAIL` | at least one mechanical check failed — "done" may not be claimed (exit 1) |
| qas | `NEEDS-OWNER` | mechanical checks green but judgment items remain — a valid loop exit (exit 2) |
| qas | `SKIP` | a per-check verdict: this check is not applicable to this change set |

## The mapping (explicit, per verdict — NOT a forced merge)

The two vocabularies stay separate; this maps meaning, it does not rename. `(none)` is a
deliberate declaration that a verdict has **no counterpart** on the other side — the checker
requires every live verdict of both vocabularies to appear exactly once, so a new verdict
cannot be added to either producer without deciding, here, what it corresponds to.

```verdict-mapping
pass <-> PASS
BLOCKED <-> FAIL
override <-> (none)
ERROR <-> (none)
FAIL-OPEN <-> (none)
disabled <-> (none)
(none) <-> NEEDS-OWNER
(none) <-> SKIP
```

**Mapped (2 pairs)** — same meaning, historical spellings:

- `pass` ↔ `PASS` — "examined, nothing to answer for." The case difference is each producer's
  frozen history, not a disagreement.
- `BLOCKED` ↔ `FAIL` — "examined and refused; the claimed step may not proceed" (a refused
  commit / a refused "done").

**Deliberately unmapped, gate side (4)** — each names a capability verify.py refuses to have:

- `override` — the gate's readable escape hatch. verify.py has NO escape hatch on purpose: an
  override on the Definition-of-Done verifier would be self-approval, the exact thing the QAS
  gate exists to prevent.
- `ERROR` — "the gate broke and fail_closed refused." verify.py needs no separate spelling for
  its own breakage: an unwired or broken verifier surfaces as `FAIL`/exit 1 (the silent-capture
  rule, FC-001) — fail-closed by construction.
- `FAIL-OPEN` — "the gate broke and allowed unexamined." verify.py never fails open, so a
  counterpart would describe a state it cannot be in.
- `disabled` — the gate's visible opt-out (inert-by-default, the memory-and-recall design note). verify.py has no inert
  mode: absent config is a loud `FAIL`, never a quiet skip.

**Deliberately unmapped, qas side (2)** — each names a capability the commit gate cannot have:

- `NEEDS-OWNER` — a deferral to human judgment. The commit gate cannot defer: at commit time it
  must allow or refuse, so no gate verdict can mean "ask the owner later."
- `SKIP` — "this check does not apply to this change set", a per-check verdict. The gate's
  nearest neighbour is a `pass` whose detail says `no-files`/`clean` — deliberately NOT a
  separate verdict, because the watchdog counts alarms, not applicability.

## Adding to this table

- **New verdict on an existing producer:** add it to the vocabulary block AND the mapping block
  (mapped or `(none)` with a written why), teach `_gate_health()` to count it if it is a
  gate-log alarm, then run `verdict_vocab_test.py`. The checker fails until all of that agrees.
- **New producer file:** add it to the producers block with its vocabulary key; if the key is
  new, add a vocabulary row (and mapping rows if it is a live vocabulary). The checker fails a
  listed producer whose key has no row, and a producer whose emitted strings drift from its row.
