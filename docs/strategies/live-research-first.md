---
name: live-research-first
trigger: The question touches a fast-moving dependency (model prices, platform APIs, vendor capability) and you're about to answer from training memory.
family: research
maturity: proven
---

**What it is** — A picture counts as *current* only with a DATED source — a capability note inside its
freshness window, or research done this session. Training memory carries no date, so it never qualifies
on its own.

**When to reach for it** — Build-vs-adopt, pricing, platform limits, integration mechanics; before any
decision resting on "how X works." A confident wrong answer is worse than "let me verify."

**How to run it** — (1) per dependency, ask "is my picture current *and* dated?"; (2) if not → research
live first, cite source + date; (3) write the finding to a capability note with a `Last verified:` date
and a freshness window, so the file — not your memory — is the durable knowledge.

**When it MISLEADS** — Not needed for stable fundamentals; don't re-research what a fresh dated note
already covers. But EVENTS (a release, a deprecation, a failure that smells like a platform change)
reset the clock regardless of the window.

**Example** — A build-vs-adopt call was resolved by dated research (no existing option fit; a licence
rider on the near-match) instead of a guess. Related: [[dialectic-back-and-forth]].
