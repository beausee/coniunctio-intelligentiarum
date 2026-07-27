---
name: double-loop-learning
trigger: The same class of problem recurs, a gate/rule failed, or your instinct is to add ONE more rule.
family: diagnose
maturity: proven
---

**What it is** — Correct not just the failed action but the *governing system* that produced it.
Single-loop learning changes the action (add a status meeting); double-loop changes the norm,
mechanism, or objective behind it (question the norm that made the meeting necessary). (Argyris.)

**When to reach for it** — A bug that is really an *instance of a class*; a correct control that
didn't fire; any "we should just be more careful next time."

**How to run it** — (1) name the immediate error; (2) ask what *system* allowed it — incentive,
missing mechanism, wrong default, prose-that-decays; (3) change *that*, not the instance; (4) verify
the whole class — not just this case — can no longer recur.

**When it MISLEADS** — Over-applied, every one-off bug becomes a philosophy project. Reserve for
recurring or high-cost classes; genuine one-offs get a single-loop fix and move on.

**Evidence log**
- 2026-07-24 — reframed the 92%-vs-8.8% bug as the *self-oracle / skippable-gate* class → produced
  the enforcement and recall design notes instead of a one-off patch. **Worked.**
  ↳ links: [[poka-yoke-forcing-function]] · [[blameless-postmortem-to-capa]]
