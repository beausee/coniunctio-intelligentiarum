---
name: independence-verification
trigger: You're about to declare something done/correct, and the author is also the verifier.
family: verify
maturity: proven
---

**What it is** — Whoever verifies must not be whoever wrote it (DO-178C, "with independence"). For a
solo human+AI pair, independence can be a *mechanical, externally-produced* verifier — a mutation
engine, a third-party corpus, an adversarial reviewer — not necessarily a second mind. The rigour comes
from the artefact being *outside the author*.

**When to reach for it** — Any "done" claim on a risky change; self-review; "I ran the gate" (which is
unfalsifiable — only the artifact is evidence).

**How to run it** — (1) don't trust the author's account of itself; (2) verify with a tool/corpus/
adversary produced outside the author; (3) require an *artifact*, not a report; (4) adversarial
framing: "this is broken, produce the evidence" — never "please review."

**When it MISLEADS** — A second subagent from the same model on the same diff + same green tests buys
~2.18 of 9 effective votes — near-useless. Decorrelate the *evidence*, not the weights.

**Evidence log**
- 2026-07-24 — the independent security-reviewer caught a HIGH `git commit <file>` pathspec bypass (hardening case)
  the author had missed. Fixed + regression-tested.
  ↳ links: [[differential-testing-vs-external-oracle]] · [[poka-yoke-forcing-function]]
