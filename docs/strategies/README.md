# The strategy repertoire — how we solve, banked so we never re-derive it

> **The method layer.** Recall remembers the *problem and its fix*; this remembers the ***method***. Each
> card is one problem-solving strategy: what it is, the problem-signature it fits (`trigger`), how to
> run it, when it misleads, and an evidence log of real use. A strategy earns its rank
> `seed → used → proven` by being used and working — not by sounding clever.

**Auto-recall (you don't have to remember to look).** The `SessionStart` hook
(`scripts/harness-gates/session_gate.py`) builds a tiny index from these cards' `name`/`trigger` and
injects it every session — the faint always-present latticework. Pull the full card (Read / `rag.py
query`) only when a trigger matches. *Inject small, pull big* (the recall stack, one layer up).

**Select explicitly (the model-native inversion of human intuition).** At problem intake, name the
candidate strategies, the problem-signature, and pick the best-fit *with a reason*. Breadth + written
reasons is the seat's strength; it also leaves an evidence trail for free.

**Capture (soft first).** After solving a non-trivial problem, bank the method as a new card
(add a card or append to an existing one's evidence log). The session watchdog makes a stale repertoire
mechanically visible — a log, not a nag. Harden to a required artifact only if the log shows skipping.

**Home & propagation.** Cards are git-versioned markdown, so every agent working in the repo — and every future one — can recall them. The format + hook + this folder are harness paths that travel to other projects via the template.
