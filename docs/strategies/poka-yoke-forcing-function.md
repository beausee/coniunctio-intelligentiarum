---
name: poka-yoke-forcing-function
trigger: Enforcement depends on someone/something REMEMBERING or CHOOSING to invoke it — a control that must be invited.
family: fix
maturity: proven
---

**What it is** — Make the error structurally impossible instead of prohibiting it. Shift from "don't do
X" (a prohibition, which decays) to a mechanism outside the actor that can't be skipped (a hook, a
physical constraint). *A control that must be invited is not a boundary.* A diesel nozzle won't fit a
gas tank. (Shingo / Toyota; forcing function, Norman.)

**When to reach for it** — A correct rule that doesn't fire; prohibition-shaped controls; "we'll be
careful" plans; anything whose enforcement is prose.

**How to run it** — (1) find where the failure is *physically possible*; (2) install a mechanism
OUTSIDE the actor that blocks it, or makes its *absence* mechanically visible; (3) prefer prevention;
(4) if you can't prevent, a log/watchdog that surfaces absence is the fallback.

**When it MISLEADS** — Not everything can or should be hard-blocked; over-enforcement annoys and gets
disabled. Start soft (make absence visible), harden to a hard block only on evidence of skipping.

**Example** — "Never call it done without a review" (prose; omission constraints decay over a long
session) was replaced by a commit-boundary hook that blocks a risk change lacking evidence, plus a
session watchdog. Related: [[double-loop-learning]] · [[independence-verification]].
