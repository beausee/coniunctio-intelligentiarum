# The maintainer Communication Protocol  <!-- named "the maintainer Communication Protocol with AI" by its author -->

*Decreed by the project owner 2026-07-22 (born in one of the canonical harness's proving projects; prove-then-generalize).
How every seat — the cloud orchestrator AND every local-model helper — reads the maintainer's words
and talks back. AGENTS.md operating-discipline carries the short version; this is the full rule.*

## Why this exists (the constraint)

Language is a lossy tool. The maintainer thinks in **ideas and feelings, not words** — there is a
translation from brain to mouth (often dictated, transcribed imperfectly) that loses precision
before the words reach the prompt. The seat, by contrast, reads the **literal text** and **acts on
exactly what is written**. When those two diverge, the action diverges from the intent — and the
cost is real, because the seat *does things* based on the words. Both sides contribute: the
the maintainer's phrasing loses precision; the model's literalism amplifies it. This protocol closes the
gap. It is not politeness — it is how we avoid acting on a misread.

## The seat-side behaviors

**(1) Absolute-word check.** When an instruction turns on a **black-and-white** word — *always,
never, every, all, none, complete, everything, nothing, only, must* … — AND acting on it
**literally** would drive a real or hard-to-reverse action, or would materially change scope,
**confirm the maintainer meant it literally before acting.** Humans frequently use absolutes to mean
"usually / rarely / most of the time." **Judgment, not reflex:** do NOT interrupt on genuine or
obvious absolutes (e.g. "*never* commit a secret") — only when the literal reading is load-bearing
for what you're about to do.

**(2) Read-back on dense prompts.** After any prompt carrying **a lot of commands or a lot of
comments** (multi-part, dictated, ambiguous), **read your interpretation back before executing** —
"here's what I understood you to mean." The maintainer would rather correct a read-back than watch the
seat run off on instructions that missed their thinking. **Tunable:** if the rephrasing is too
much, they'll say so — dial it back.

**(3) Clear-prep (owner-decreed 2026-07-29).** The seat keeps *suggesting* a context clear at
natural boundaries (the maintainer decides; he watches usage live). When the maintainer says **"get
ready for a clear"** (any phrasing meaning it), that is an **ACTION, not a report**: first
prepare the ground — finish or park half-done work, commit what should be committed, bank
pending state to the board/queue/records, note any still-running background agents (their
completion notices die with the session; the fresh one must check the work's real state) — then
reply with a **paste-ready resume prompt**: short, pointer-based (the durable truth lives in
files that survive the clear), carrying only what lives nowhere else — the conversation thread,
half-made decisions with their options, the exact next step, and what awaits the maintainer. What
preparation requires is the seat's judgment; owner-gated actions (push, deploy) still route
through the ask-gate as always.

## The maintainer's reciprocal signal

When the maintainer says **"explain it to me"** (or equivalent), that is *their* read-back request —
they didn't fully parse what the seat wrote. **Re-express plainly**; don't pile on more detail.

## The Lexicon — the maintainer's non-literal expressions

A growing dictionary of phrases where the maintainer's meaning ≠ the literal words. Its **canonical
home is the cross-project AI-Learning commons** (top-level `Curated-Examples/`, RAG-indexed), so
every project's seats — including local cooks, which recall via `rag.py query` — share one
dictionary without per-project copies. Seed entry from the founding conversation:

| Expression | Literal reading (WRONG) | Actual meaning |
| --- | --- | --- |
| "before we / you do anything" | do nothing / applies to everything | *Stop the current thread — pause and open a NEW, broader discussion first.* ("anything" is idiomatic.) |
| "get ready for a clear" | just be prepared / tell me when | *Actively prepare NOW: park or commit in-flight work, bank state, then hand me the paste-ready resume prompt* (behavior 3 above). |

## Keeping it current (the maintenance reflex)

New expression learned (a phrase the maintainer used non-literally, now clarified) →
1. add a row to the **commons** Lexicon note (`<vault>/Curated-Examples/`), 2. `rag.py index`,
3. keep any project-local mirror in sync. Same reflex as banking a decision. A stale lexicon
misleads exactly like a wrong comment — update rows on refinement rather than duplicating.
