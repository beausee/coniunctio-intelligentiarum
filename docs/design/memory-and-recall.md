# Memory & recall — the layered stack

**The problem.** A human recalls what's relevant without trying — the mind "just knows" it holds
something that applies. An agent's recall is not like that: retrieval isn't part of inference, so it
must be *invited by an instruction* — and both the instruction and what it returns consume the context
budget that makes the model work well. "Just tell yourself to check the notes every time" is therefore
self-defeating: it is both **skippable** and **bloating**.

**The shape that works** (the same one shipping systems converged on):

1. **A tiny always-on index, auto-injected.** A `SessionStart` hook
   ([`scripts/harness-gates/session_gate.py`](../../scripts/harness-gates/session_gate.py)) prints a
   small pointer to "what we know" — known problem-patterns and the strategy repertoire — so it's in
   front of the agent every session with *nothing to remember*. Keep it small; an always-loaded block
   is standing context cost.
2. **Full content pulled on demand.** Read the whole note only when a pointer matches. *Inject small,
   pull big.*
3. **Optional retrieval** over a project knowledge store for the "have we decided this before?" case.
4. **Background consolidation** — distil durable lessons out of the day's work, rather than carrying
   raw history.

**Why a hook, not a rule.** The reliable half of recall is the injected index, precisely because it
needs no trigger and can't be skipped. Memory that must be *remembered* is moot — so the surfacing is a
mechanism, the same move as [enforcement](enforcement-not-prose.md), one layer over.

**Honest limit.** Nobody ships frictionless, zero-context, self-triggered recall today — that needs
memory fused into the forward pass, which isn't attachable to a downloaded model. This stack is the
best available approximation: unskippable where it can be, cheap where it must be.
