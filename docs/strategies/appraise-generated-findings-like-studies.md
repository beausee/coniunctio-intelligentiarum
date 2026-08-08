---
name: appraise-generated-findings-like-studies
trigger: You are about to act on findings another agent (or a council, a tool, or your own earlier pass) produced — and you have not reproduced them.
family: verify
maturity: used
---

**What it is** — Treat AI-generated findings the way a scientist reads a study: check the methods,
reproduce the results, rate the source — never accept a conclusion because its *tone* is rigorous.
Reviews, council answers, subagent reports and your own past syntheses are all STUDIES with
unstated methods, and they fail in study-shaped ways: unreproducible measurements, overclaimed
mechanisms, conclusions that outrun the data.

**When to reach for it** — Before synthesizing any multi-agent output (council, review fleet,
verification panel); before acting on a subagent's "I measured/checked/confirmed X"; before
citing a paper you know only from its abstract or a summary of it.

**How to run it** — (1) **Reproduce every load-bearing measurement yourself** — the numbers that
change the decision. (2) **Verify every load-bearing code/system claim against the artifact**,
not the description of it. (3) Treat **disagreeing numbers from "convergent" sources as a red
flag, not as confirmation** — disagreement means they measured different things. (4) Record
which claims failed verification, next to the findings themselves. (5) For papers: read the full
text; abstracts have twice changed a design's foundations in one day here.
(6) **When the findings are about a CHANGE, reproduce against the BASELINE too.** For every
blocking finding ask "does the code before my change do this as well?" — run it at HEAD, don't
reason about it. A real finding that reproduces identically at HEAD was INHERITED, not caused,
and it belongs in the queue, not in this commit. This question decides SCOPE, and reviewers
systematically do not ask it: they see the diff, so everything they find looks like the diff's
fault. Without it a good review silently converts one task into four entangled ones.

**The three biases it exists to catch** (all observed live, same session):
- **Criticism reads as rigor.** A finding that attacks your work FEELS credible — adversarial
  tone is not evidence, exactly as confident methods prose in a weak study is not evidence.
- **Correlated lenses masquerade as independence.** N agents from one model under N prompts are
  ONE instrument with N settings (Knight-Leveson): convergence across them is weaker evidence
  than it looks, and their shared blind spots are invisible from inside.
- **Primed briefs manufacture findings.** A brief that says "assume there are defects and hunt"
  is a demand characteristic — some findings will exist to satisfy the prompt. Ask for the
  hunt anyway (it works), but discount accordingly and verify before acting.

**When it MISLEADS** — Don't let verification become re-doing the work: reproduce the
*load-bearing* claims, not every sentence. And a failed verification kills the CLAIM, not
necessarily the IDEA — the "ask-list is unforgeable" claim below was false as stated, yet the
ask-list itself survived as a weaker-but-real control once honestly relabeled.

**Evidence log**
- 2026-07-29 — Seven-lens council on ADRs 0011–0014. The chair (this seat) initially accepted the
  council's measurements unverified — including reporting three DISAGREEING commit-counts
  (22/23/28) as "independently confirmed." The owner directed a study-grade appraisal.
  Verification pass: most structural claims reproduced; **five claims failed**, including two the
  revised design was RESTING on ("the ask list is unforgeable" — false, Bash bypasses Edit
  rules; "origin/main is genuinely external" — false, `git update-ref` moves the local tracking
  ref). Acting unverified would have shipped a false boundary into the accepted program. Recorded internally.
  ↳ links: [[independence-verification]] · [[differential-testing-vs-external-oracle]] ·
  [[no-unfalsifiable-confirmation]]
- 2026-07-29 — Away-queue rank 8 (evaluator tripwire). THREE passes, and each one overturned the
  last. The builder reported clean success (22/22, all suites green). An independent
  security-reviewer subagent — deliberately not told what the builder claimed — BLOCKED it with
  four HIGH findings and named all four must-fix-before-commit. Reproducing all four on fixtures
  the coordinator wrote itself then split them in half: **two were regressions this change
  introduced** (the manifest hashed the worktree, so a push laundered an uncommitted tamper into
  the reference and a later offline session read "🔒 matches" where the pre-feature world read a
  loud NO REFERENCE — the feature was quieter than not having it; and the readability collapse
  made a lone committed tamper anonymous, with the build's OWN test asserting that anonymity),
  while **two reproduced identically against session_gate.py at HEAD** and were therefore
  inherited, not caused. The inherited pair became queue ranks 13/14 instead of growing the task.
  Two lessons: neither the builder nor the reviewer was right alone — trusting either would have
  shipped a detector quieter than no detector; and practice (6) is what kept an accurate review
  from quadrupling the scope. Recorded internally.
  ↳ links: [[independence-verification]] · [[no-unfalsifiable-confirmation]] ·
  [[poka-yoke-forcing-function]]
