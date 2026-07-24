---
name: double-loop-learning
trigger: The same class of problem recurs, a gate/rule failed, or your instinct is to add ONE more rule.
family: diagnose
maturity: proven
---

**What it is** — Correct not just the failed action but the *governing system* that produced it.
Single-loop learning changes the action; double-loop changes the norm, mechanism, or default behind it.
(Argyris.)

**When to reach for it** — A bug that is really an *instance of a class*; a correct control that didn't
fire; any "we should just be more careful next time."

**How to run it** — (1) name the immediate error; (2) ask what *system* allowed it — a missing
mechanism, a wrong default, a prohibition that decays; (3) change *that*, not the instance; (4) verify
the whole class can no longer recur.

**When it MISLEADS** — Over-applied, every one-off becomes a philosophy project. Reserve for recurring
or high-cost classes; genuine one-offs get a single-loop fix.

**Example** — A tool reported 92% on its own test corpus and 8.8% on real inputs. Reframing it from
"fix this tool" to the *self-oracle* class produced a structural enforcement design instead of a
one-off patch. Related: [[poka-yoke-forcing-function]] · [[blameless-postmortem-to-capa]].
