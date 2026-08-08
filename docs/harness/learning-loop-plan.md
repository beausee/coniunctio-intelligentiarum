<!--
  learning-loop-plan.md — the plan of record for the harness learning loop.
  STATUS: NOT ADOPTED. No code exists for this. It is written down so the reasoning survives a
  context clear, per the maintainer's standing preference that decisions live on a durable surface
  rather than in chat (FC-022). Queue entry: docs/status/away-queue.json rank 36.
  Research it rests on: your dated platform-capability notes (2026-08-02).
  Keep in sync with: rank 36, rank 37 (the public sentence), rank 34 (fencing, a hard prerequisite).
-->

# The learning loop — plan of record

**Mechanise memory, not judgment.**

Not because judgment matters less. Because judgment is the thing that cannot be installed, and
memory is the thing this seat actually lacks. The maintainer does not need a mechanism to consult his
own experience — he is continuous. A model is not. Every harness rule written to tell a seat *what
to conclude* is a substitute for judgment; what was missing was **continuity**: what we concluded
last time, what we expected, and whether it held.

## The loop

**Track A**, one pass over one piece of work:

> observation → decision → **expectation** → what actually happened → verdict

Three things change the *next* Track A — accumulated house knowledge, incoming research, and
**surprise** (an expectation contradicted by something that was not in the bank at all). A fourth
channel runs alongside: consulting other brains, cloud or local.

The expectation is the load-bearing field and the only genuinely new one. A log of decisions can
always be narrated into "that went fine." A log of **predictions** cannot.

## Components

1. **Track A rides the verification record.** Add `expectation` to the record the commit gate
   already forces on every risk-triggering change. No new store. Later, `outcome` resolves it to
   `held` · `contradicted` · `unchecked`.
2. **Resolution routes the lesson.** Contradicted → a failure class (*never get caught twice*).
   Held, repeatedly → a strategy card (*this is now protocol*). Both stores already exist.
3. **Roles stay separated** (ACE's finding). *Generator* = the seat doing the work. *Reflector* =
   the seat or a local model, writing a candidate lesson in plain language. **Curator = a script.**
   No model ever edits a store — that is what produced their measured context collapse (18,282
   tokens at 66.7% accuracy rewritten to 122 tokens at 57.1%, below the no-store baseline).
   The maintainer sits between Reflector and Curator as the approver: the research is unambiguous that
   humans writing the lesson works (+5.0 points from 3 examples) and automation writing it does not
   (16 of 32 generated rules were malformed; the validator accepted a rule costing 20 points).
4. **Counters, incremented by code.** Each class and card carries `confirmed` / `contradicted`,
   incremented when an expectation resolves. Recurrence rate is then free — it *is* the counter.
5. **The watcher reports and changes nothing.** It reads expectations, counters, review cost and
   research freshness, and compares them. Its required property: **at least one input it does not
   control** (independent reviews, council findings), because a watcher that under-reports produces
   a *quieter* report, and quiet reads as good news.

## The three integrations — each aimed one step past the published guidance

Anthropic's 2026-07-24 guidance (80% of Claude Code's system prompt removed with no measurable loss)
is the most recent word on this and it cuts against how this harness is written. The plan takes it
seriously rather than filing it away, and in each case tries to go one step further.

**(a) Progressive disclosure — but MEASURED.**
Their advice: load context selectively, split into files, pull on match. Complied with: both stores
stay **retrieve-on-match, never injected whole** (the strategy repertoire already does this; the
failure registry is not injected at all, and both must stay that way as they grow — EvoMemBench
shows several memory methods dropping *below* the no-memory baseline at 128K).
**Past it:** selective loading gives no way to know the selection was *right*. Because we log
expectations, we can tell: if a lesson was retrieved and the expectation still broke, either the
retrieval or the lesson was wrong, and the counters say which. Nobody is checking whether their
progressive disclosure disclosed the right thing. Plus the standing test — periodically run
*without* retrieval and compare, because a store that cannot beat its own absence should be deleted,
not defended.

**(b) Executable specs — as a LIFECYCLE with teeth.**
Their advice: prefer code, test suites and rubrics over markdown specs.
Complied with: `failure-classes.json` already has a `check` field pointing at the test that catches
the class. We simply never treated `check: null` as *unfinished* — FC-007 and FC-008 have been null
since 2026-07-28.
**Past it:** three states, not two. A lesson is a **draft** while it is prose; **finished** when it
has a check; **proven** when that check has been shown able to fail (reversion-in-place: revert the
fix, the check must go red). Their guidance stops at "prefer executable." A check nobody has seen
fail is prose with a filename — that is FC-004, and this harness has shipped it.

**(c) Judgment over rules — but WITH A RECORD.**
Their advice: replace restrictive rules with judgment-based guidance, because rigid guardrails now
cost more than they buy.
Complied with: the six-part brief contract collapses to **one test** — *does the brief tell the
reader what they need in order to decide what to look at?* Round 1 of the rank-30 review failed
exactly that (it never named `push_gate.py`, so the reviewer never opened the file holding the worst
bypass). Six mandatory slots would not have caught it; naming the consumers would.
**Past it, and this is the sharpest point in the plan:** a judgment rule with no feedback is just a
vaguer rule. **They removed the rules and trust the model. We remove the rules and MEASURE** — the
brief is a decision, so it carries an expectation ("I expect this brief to surface X"), and the
reviewer's findings resolve it. That is *mechanise memory, not judgment* applied to their own advice.

**(d) Examples constrain — so cards stay POINTERS, and we measure whether pulling one helped.**
Their advice: detailed examples now narrow a capable model's exploration; prefer well-designed
interfaces. This bites us directly, because strategy cards and the vault's `Curated-Examples/` *are*
examples, and they are the thing this plan proposes to grow. Complied with: a card is a one-line
description in the index and full text **only when pulled on match** — never inlined into a session.
**Past it:** they give no way to know whether an example helped or hurt. Ours carries counters, so a
card that is pulled and then followed by a contradicted expectation is visible, and a card whose
harmful count exceeds its helpful count is quarantined on **measured harm** — never on opinion.

> ⏸️ **PARKED, 2026-08-04 — the design stands, the CODE does not exist.** The owner's ruling on
> away-queue rank 41: keep the prediction stream, park the quarantine, the harm ledger, local
> screening and the lifecycle report until the stream proves its yield. Measured at the time: the
> loop's entire produced value was ONE stream row that contradicted its author (which cost a schema
> and one `INSERT`), while the parked machinery had produced nothing and hosted two of round 5's
> three CRITICAL findings. `harm_ledger`, `quarantine` and `lifecycle` were **deleted** from
> `scripts/learning/curate.py` — git history is the archive. `expectation.strategy` is still
> recorded, so the ledger can be recomputed from the stream whenever it is brought back; nothing
> above needs re-deciding, only re-implementing. This note exists because a plan that describes a
> control the tree does not contain is the same shape as a control that was never wired.

**(e) Say it once — and have something that FAILS when we don't.**
Their advice: unify descriptions, stop repeating the same instruction in several places. This plan
is a repetition hazard by construction: two stores, a database, and derived counters. Complied with:
counters are **derived from the stream and never stored as a second truth** (if they disagree, the
stream wins and the counter is recomputed), and every new store gets **registered in
`docs/harness/rule-owners.json` at birth**, which is this harness's existing one-address rule.
**Past it:** "say once" is advice; a registry that FAILS the build on drift is a mechanism. We
already have the mechanism — and the need is not theoretical. Today two comments were written saying
*"keep this in sync with X"*, in two different files, and the independent review found that **nothing
checked either of them**. Two unchecked sync-pairs created in a single day is the rate this clause
exists to stop.

**(f) Auto-memory already exists — draw the boundary before we have two memory systems.**
Their advice notes Claude now preserves memories automatically rather than by hand. That is live in
this session. Honest positioning: auto-memory covers **this seat only** — it is not shared with the
local models, not auditable, and not approved by the maintainer. So the loop still earns its place. But
without a boundary we will run two memory systems that drift, which is FC-011 with extra steps.
**The boundary:** personal working memory holds *who the maintainer is and how he prefers to work*; the
loop holds *what this project learned* — failure classes, strategies, expectations and outcomes. A
fact about the maintainer never enters the stores; a project lesson never lives only in personal memory.

## Where things are stored — SQLite for the stream, git for the lessons

*(Approved by the maintainer 2026-08-02. Checked first, not assumed: this repo currently uses **no
database at all** — the traces are `.jsonl`, and the RAG vault's search index is a JSON file holding
vectors.)*

The split follows the nature of the data, not preference:

| Data | Store | Why |
|---|---|---|
| **Event stream** — expectations, outcomes, timings, counters | **SQLite** | thousands of machine-written rows queried by time and class. Schema enforced **at write time**; atomic; safe under concurrent writers |
| **Approved lessons** — failure classes, strategy cards | **JSON in git** | few entries, prose, human-approved. History, diff review and recoverability matter more than query speed |

**The failures this fixes are ones we have already had, not hypothetical ones.** The trace stream
holds 262 rows with no field distinguishing a real row from a test fixture — a constraint would have
refused them, and that defect is why the Phase-5 retro is parked (ADR 0012 amendment 1). The
parallel suite runner needed a whole-run `flock` because an overlapping writer could snapshot a
half-written file and persist the corruption.

**What git gives that a database does not:** full history, review, and recovery. So the event DB
**exports a snapshot into git periodically** — the query layer is SQLite, the durable audit trail is
still git. If the database file is lost, the snapshot restores it; if a row is wrong, the history
shows when it changed.

**Cost of this choice: none in dependencies.** `sqlite3` is in the Python standard library — no
install, no `ask`-gated dependency change, nothing extra to break on another machine. It fits the
stdlib-only house style of `scripts/harness-gates/` and `scripts/qas/`.

**Gotcha to carry:** the database must never become the *only* copy of anything a human approved. A
lesson lives in git; the stream lives in SQLite; the counters are DERIVED from the stream and may be
rebuilt at any time. If a counter and the stream ever disagree, the stream wins and the counter is
recomputed — never the reverse.

## What is deliberately NOT built

No new store. No automated judge deciding which lessons live. No model-driven merging or rewriting.
Nothing injected wholesale. Nothing shared to other projects before rank 34 fences recalled text —
shared experience stores show **cascading degradation**, where one agent's bad lesson is amplified
rather than corrected by the next.

Automation may act on **measured harm** (an outcome that happened). It may never act on a model's
*opinion* of a lesson's quality. That distinction is the whole reason the loop is safe to automate
at all.

## Order

1. `expectation` on the verification record — smallest step, starts collecting what everything else
   needs. Measured cost: 21 of the last 50 commits would carry it, ~5 per active day, and every one
   of them already writes a record.
2. Resolution + counters (code only).
3. The watcher, reporting to the maintainer.
4. Rank 34 (fencing) — **before** anything reaches the shared commons.
5. `docs/strategies/` hardening: it is model-writable, injected into every session, and not in the
   evaluator set. That is the cascading-degradation channel, live today, not hypothetical.

## Known risks, stated rather than discovered

- **The field degrades into box-ticking.** "Expect: it works" looks identical to a real prediction.
  Defence: an expectation must be **falsifiable** — something that could be *observed* false — and
  the watcher counts how many were ever actually checked. A low number means the field is theatre.
- **The stores starve.** `docs/strategies/` is doing it right now: the session banner reads
  "11 cards; last captured 2026-07-29, 18 commits since." Same disease the failure registry had
  before rank 30 — fed by goodwill, and the goodwill stopped. Which is why resolution, not memory,
  triggers the write.
- **Not perfect on day one, deliberately** (the maintainer, 2026-08-02). Start on the best hypothesis,
  observe the consequences, adjust. The one class this cannot self-correct is an error that makes
  itself unobservable — hence the watcher's uncontrolled input, and hence the beats-its-absence test.

## The prediction

Stated in advance so it can be falsified: **if we mechanise memory, judgment and insight will
follow.** The maintainer owns this hypothesis knowingly. The competing hypothesis is that memory
merely produces better-informed versions of the same mistakes.

Test, which is the maintainer's own standard — *no patient dies that could have been saved*; errors are
fine, the **same** error twice is not: **do registered classes stop recurring?** If a class recurs
three times with the loop running, the loop is scaffolding around something that is not happening,
and that must be reported as such rather than explained away.

Baseline recorded 2026-08-02, and it is not flattering: **FC-024 recurred within hours of being
banked** — the review freeze leaked the builder's claims via `state.json`, that was fixed, and it
leaked again via `__pycache__`.
