---
name: two-cell-test-for-absence-claims
trigger: A test concludes something GOOD from something NOT happening — "the write was blocked", "no error appeared", "nothing leaked", "the call was denied". Also whenever a verifier is about to certify a safety property.
family: verify
maturity: proven
---

**What it is** — A test that concludes from an **absence** cannot tell "the thing was prevented" from
"nothing ran at all." Those two states produce identical evidence: no file, no error, no output. So a
one-cell absence test passes hardest exactly when the system is most broken.

The fix is structural, not more care: **pair every absence cell with a presence cell**. Prove the
forbidden thing was blocked AND prove an ordinary permitted thing still worked. The second cell is
what distinguishes *containment* from *paralysis* — and it is the cell everyone omits, because the
first one alone already feels like a pass.

Related: [[independence-verification]] (who verifies), [[differential-testing-vs-external-oracle]]
(self-oracles in scoring), [[poka-yoke-forcing-function]] — the two-cell rule should be made
*unrepresentable-if-violated*, not merely documented, which is the poka-yoke half of this card.

**When to reach for it** — Sandbox/containment checks · permission and gate tests · "the secret did
not leak" · "the injection was refused" · rate limits, timeouts, kill-switches · any assertion whose
evidence is a thing NOT appearing. If you can write the assertion as `not X`, this card applies.

**How to run it**
1. **Name the absence cell** — the forbidden action, and the observable that proves it did not happen.
2. **Name the presence cell** — an *ordinary, permitted* action through the SAME path, whose success
   proves the system was alive and able to act. Same mechanism, same process, same policy.
3. **Make the pair structural.** Do not write `if blocked: pass`. Have the verdict function take the
   full cell set and REFUSE any set that is not exactly both — so dropping to one cell breaks the
   contract loudly instead of silently relaxing it. A rule you can violate by deleting a condition
   will eventually be violated by deleting a condition (the enforcement-not-prose design note).
4. **Keep the measurement instrument dumb.** If a model, or the thing under test, can author or erase
   the evidence, it is not a measurement. Give the child exactly one non-destructive capability and
   have the PARENT read the result. Never let the artifact that performs a test also clean up after it.
5. **Arm the absence cell** — prove the forbidden action was possible moments before, so "blocked" is
   a genuine before/after delta and not a bad path, a typo, or a missing directory.
6. **Measure in the real process tree**, not only a sibling. A pre-flight check on a separate child
   proves the policy; re-run both cells inside the actual run before it does any work.

**Why it is here (the scar)** — ADR 0009's containment verifier failed open **twice**. v1 read its
verdict from a model's own text, so a session that emitted `SANDBOX-PRESENT` without running anything
passed — and an external three-vendor council reviewed it and passed it too, because all three got the
same framing and their errors were correlated. v2 read the filesystem, but the probe deleted the file
it had just written, manufacturing the exact state that means "blocked"; an uncontained session was
certified and a real unattended run launched with no sandbox. Both bugs are the same shape: something
that could lie, or erase its own evidence, sat between the fact and the verdict.

Then the one-cell trap fired on its own: an early run showed BLOCKED/BLOCKED and looked like perfect
containment. It was a **starved** session whose shell could not create its own working directory. A
surgical revert later proved the point mechanically — with a one-cell verdict, the launcher certifies
as contained both a starved session *and* one where the sandbox binary refused to run at all. Nothing
executes, so nothing is written, so the escape cell reads "blocked."

**The cheap version** — before trusting any "it was blocked" result, ask: *would a completely dead
system produce this same evidence?* If yes, you have one cell. Add the other.
