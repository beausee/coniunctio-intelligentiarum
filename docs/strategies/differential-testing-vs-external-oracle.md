---
name: differential-testing-vs-external-oracle
trigger: You wrote BOTH the tool and its tests/corpus, and it scores suspiciously well (a self-oracle).
family: verify
maturity: proven
---

**What it is** — Measure against inputs and an oracle produced *outside your own imagination* — a real
labelled corpus, rival implementations, metamorphic relations — because a self-authored corpus measures
the author's imagination, not the world. (Construct validity; the test-oracle problem.)

**When to reach for it** — Detectors, classifiers, any tool whose test data you invented; a 90%+
self-scored result (treat it as an anomaly to explain, not a win).

**How to run it** — (1) find a real external corpus; (2) run rival tools as secondary oracles; (3) add
metamorphic relations that need no ground truth (e.g. replacing the entropy-bearing part of an input
MUST flip a detector's verdict); (4) anything a rival flags that you miss → a permanent regression test.

**When it MISLEADS** — Independently-written implementations still fail together (Knight–Leveson) —
treat human-labelled ground truth as primary, rival tools as a bonus. Mutation testing fixes the
*tests*, not the *corpus* — don't fix one and feel done.

**Example** — A detector scored 92% on a self-made corpus and 8.8% on real inputs; only an external,
human-labelled corpus surfaced the gap. Related: [[independence-verification]].
