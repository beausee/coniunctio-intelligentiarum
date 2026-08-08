---
name: known-good-differential-and-yokoten
trigger: Part of your system does a job reliably and another part does the SAME job badly — or you are stuck on a component that resists fixing.
family: diagnose
maturity: proven
---

**What it is** — Two moves that belong together. **(1) Known-good differential:** when two components
answer the *same question* and one is trustworthy while the other is not, the working one is a
**control**, not just a neighbour. Diff them and the surviving difference is the cause — no theorising
required. **(2) Yokoten** (横展, lean's *horizontal deployment*): once a mechanism is **proven** in one
place, deploy it laterally to every comparable place, instead of repairing each site in its own idiom.

The pair is the natural partner of [[blameless-postmortem-to-capa]]: CAPA fixes the instance and the
class *here*; yokoten carries the proven countermeasure *sideways*. It is distinct from
[[differential-testing-vs-external-oracle]], whose trigger is narrow — "I wrote the tool AND its
corpus and it scores suspiciously well." That card is about self-oracles in *scoring*. This one fires
on a different signature: **asymmetric reliability between two of my own subsystems.**

**When to reach for it** — A component that keeps failing while a sibling succeeds; a fix that will
not stick; "why does it work over there?"; a blocked problem where a *different* part of the system
already solved the same thing. Also whenever you have just proven a mechanism: ask immediately where
else it belongs (the yokoten half is the one people skip).

**How to run it** — (1) State the question BOTH components answer, in one sentence — if you cannot,
they are not comparable and this is the wrong card. (2) Name every structural difference between them
(who runs it, what is in the measurement path, who owns the evidence). (3) Test the differences, do
not reason about them — the point is that a control makes measurement cheap. (4) Transfer the working
mechanism rather than patching the broken one. (5) Sweep for every other site the proven mechanism
belongs at, and say plainly which ones you did NOT convert.

**When it misleads** — The two components may differ for a *reason* (different threat model, different
platform primitive), so transfer can smuggle in an assumption that was only valid on the working side;
state the assumption when you port it. A working half can also be working *by luck* — confirm it is
right for the right reason before promoting it to reference. And yokoten applied to **values** rather
than **mechanism** is exactly what the harness-ownership design note forbids: spread the mechanism, never another project's
cost ceilings or model pins.

**Evidence log**

- **2026-08-06 — ADR 0009 Phase 5 tuning session (worked; this card's origin).** Two sandbox
  verifications answered "is this session confined?". The **srt/local-seat** path was reliable; the
  **native orchestrator** path certified an *uncontained* session as contained, twice, the second time
  after an external council reviewed and passed it. Diffed them: the reliable one ran a *deterministic
  non-LLM child* under the sandbox and the parent inspected the result itself; the unreliable one asked
  an *LLM session* to run a probe and report back (v1 grepped the session's text; v2 read a file the
  session's probe wrote — and the probe deleted its own evidence on success, manufacturing a false
  "contained"). Surviving difference: **a model was in the measurement path.** Fix by transfer, not by
  repair — wrap the unattended orchestrator session in srt from the outside, the mechanism already
  proven that morning. This also sidestepped a separate blocker: the native sandbox does not engage in
  `claude -p` on this machine at all (measured across `--settings`, project scope, user scope, and a
  *trusted* workspace — all UNCONTAINED), so the transfer replaced a non-functional dependency instead
  of debugging it. The owner named the gap: the method had a name and we did not have a card for it.
