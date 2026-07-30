---
name: live-research-first
trigger: The question touches a fast-moving dependency (AI models/pricing, platform APIs, vendor capability) and you're about to answer from training memory.
family: research
maturity: proven
---

**What it is** — A picture counts as *current* only with a DATED source — a capability file inside its
freshness window, or research done this session. Training memory carries no date, so it never qualifies
on its own. (containment is architectural, not prompting)

**When to reach for it** — Build-vs-adopt, pricing, platform limits, integration mechanics; before any
decision resting on "how X works." A confident wrong answer is worse than "let me verify."

**How to run it** — (1) per dependency, ask "is my picture current *and* dated?"; (2) if not → live
search first, cite source + date; (3) write findings to
`your dated platform-capability notes<x>.md` with `Last verified:` + `Freshness-window:`.

**When it MISLEADS** — Not needed for stable fundamentals; don't re-research what a fresh dated file
already covers. But EVENTS (a release, a deprecation, a build failure smelling of a platform change)
reset the clock regardless of the window.

**Evidence log**
- 2026-07-21 — build-vs-adopt for the message bus resolved by dated research (no registry bus existed;
  a licence rider on the near-match) instead of a guess. **Worked.**
  ↳ links: [[dialectic-back-and-forth]]
