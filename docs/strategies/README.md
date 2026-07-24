# The strategy repertoire — how we solve, banked so we never re-derive it

Each card is one problem-solving strategy: what it is, the problem-signature it fits (`trigger`), how
to run it, when it misleads, and a short example. A strategy earns its rank `seed → used → proven` by
being used and working — not by sounding clever.

**Auto-recall (you don't have to remember to look).** The `SessionStart` hook
(`scripts/harness-gates/session_gate.py`) builds a tiny index from these cards' `name`/`trigger` and
injects it every session — a faint, always-present latticework. Pull the full card only when a trigger
matches. *Inject small, pull big.*

**Select explicitly.** At problem intake, name the candidate strategies, the problem-signature, and
pick the best-fit **with a reason** — rather than reaching for whatever's nearest.

**Capture (soft first).** After solving a non-trivial problem, bank the method with `/capture-strategy`
(add a card, or append to an existing card's example). The session watchdog makes a stale repertoire
visible — a log, not a nag.

Design note: [`../design/strategy-repertoire.md`](../design/strategy-repertoire.md).
