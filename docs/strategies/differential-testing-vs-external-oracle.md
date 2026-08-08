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

**How to run it** — (1) find a real external corpus (e.g. SecretBench); (2) run rival tools as
secondary oracles; (3) add metamorphic relations that need no ground truth (replace the entropy-bearing
part with XXXX → verdict MUST flip off); (4) anything a rival flags that you miss → permanent
regression test.

**When it MISLEADS** — Independently-written implementations still fail together (Knight-Leveson) —
treat human-labelled ground truth as primary, rival tools as bonus. Mutation testing fixes the *tests*
(half A), NOT the *corpus* (half B) — don't fix A and feel done.

**Evidence log**
- 2026-07-23 — the prompt-guard scored 92% on a self-made corpus, **8.8%** on the maintainer's real credentials.
  Diagnosed in `docs/design/why-tests-pass-but-tools-are-weak.md`.
  ↳ links: [[independence-verification]]
