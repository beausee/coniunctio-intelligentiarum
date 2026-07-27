---
name: adopt-and-improve-loop
trigger: You're about to build any new tool, capability, or subsystem.
family: decide
maturity: proven
---

**What it is** — The standing build method: name what it's FOR → survey prior art live → dissect
mechanism → adopt what exists → **DESIGN IT WITH the maintainer, and the gap falls out of that (gate)** →
design = adopted parts + gap closed → build → **prove it does its job HERE (gate)** → bank + propagate. Take the best of each piece and make
it better than we found it. Full text: `docs/strategies/adopt-and-improve-loop.md`.

**When to reach for it** — Every new tool/capability/subsystem. This is the meta-strategy the others
plug into.

**How to run it** — Run the nine steps in order; don't skip the front (steps 1–4 — you'll reinvent
what exists) or the back (step 7 — you'll ship something that runs but misses its purpose).
**Step 4 is a CONVERSATION** (the maintainer 2026-07-25): he gives the context and the friction, the seat brings
the live survey, and the gap is the distance between them. Never ask "what's the gap?" cold — it is
unanswerable in the abstract, which is exactly how it stalled. **No gap is a valid answer**: adopt
as-is, or rebuild for STRUCTURAL fit and say that is the reason.

**When it MISLEADS** — Tedious by design, and the tedium IS the point — but don't run the full survey
for a trivial mechanical change. Scale it to the stakes.

**Evidence log**
- 2026-07-23 — codified after two tools failed at opposite ends of it (the envelope skipped research
  1–4; the browser + M365 connector skipped proof 7).
- 2026-07-25 — step 4 rewritten as a design conversation. The browser tool's gap sat unanswered for
  days because the seat kept asking cold; the maintainer: the phrase "name the gap" meant nothing to him out
  of context. Design-first also gave the missing outcome: a tool with NO gap is adopted as-is, or
  rebuilt only for structural fit.
  ↳ links: [[live-research-first]] · [[dialectic-back-and-forth]]
