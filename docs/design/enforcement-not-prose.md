# Enforcement is a mechanism, not a sentence

**The problem.** Most attempts to make an agent reliable are *prohibitions in prose* — "never ship
without tests," "always run the security check." Two measured effects break that:

- **Prohibitions decay.** Constraints shaped "never do X without Y" (omission constraints) lose
  adherence over a long session — and they fail *silently*, while every other signal still looks
  healthy. Commission constraints ("produce X") hold far better. A rule that must be *remembered*
  is the fragile kind.
- **Context compaction can delete them.** When a long session is summarized, a soft project-specific
  rule is among the first things to fall out — and the agent then behaves as if it never existed.

**The principle.** *A control that must be invited is not a boundary.* If firing the control is the
agent's own decision, the control is only as reliable as the agent's memory and mood at that moment —
which is exactly what fails deep into hard work.

**The mechanism.** Move enforcement *outside* the model, into a hook the model never decides whether to
run. In this repo that's a `PreToolUse` hook on `git commit`
([`scripts/harness-gates/verification_gate.py`](../../scripts/harness-gates/verification_gate.py)): a
commit that touches a **risk-trigger** (secrets, auth, access-control, schema/migrations, dependencies,
deploy, the harness itself) is **blocked** unless the same commit carries a verification record, or the
message carries an explicit, greppable override tag. Non-risk commits pass silently.

This inverts the constraint from a **prohibition** ("never call it done without a check") into a
**required artifact** ("`done` requires the evidence record") — a shape that holds where prose rots.

**Honest limits.** This is a *seatbelt*, not a containment wall: it fails **open and loud** so a bug in
the gate never locks you out of committing your own work (a session watchdog surfaces that it errored).
And v1 accepts the *presence* of a well-formed record; binding the record to the specific diff
(anti-rubber-stamp) is stated as future work, not hidden. See
[`../../scripts/harness-gates/README.md`](../../scripts/harness-gates/README.md).
