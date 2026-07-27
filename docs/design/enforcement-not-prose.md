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
run. In this repo that is a git **`commit-msg`** hook
([`scripts/harness-gates/commit_gate.py`](../../scripts/harness-gates/commit_gate.py), wired via
`core.hooksPath` → [`scripts/git-hooks/`](../../scripts/git-hooks/)): a commit that touches a
**risk-trigger** (secrets, auth, access-control, schema/migrations, dependencies, deploy, the harness
itself) is **blocked** unless the same commit carries a verification record, or the message carries an
explicit, greppable override tag. Non-risk commits pass silently.

This inverts the constraint from a **prohibition** ("never call it done without a check") into a
**required artifact** ("`done` requires the evidence record") — a shape that holds where prose rots.

**Why the enforcement point moved (and what it deleted).** The first version was a `PreToolUse` hook
that inferred what a commit would do by *parsing the bash command string*. An audit found
roughly ten distinct bypasses across four rounds — and the telling part is that rounds 2 and 3 were
each caused by the previous round's fix. Correctly parsing shell (aliases, `cd`, `-C`, heredocs,
here-strings, line continuations, nested `bash -c`, several commands per call) is not a winnable
target for a stdlib tokenizer. Asking git for the staged set instead does not *patch* that bypass
class, it **deletes** it: there is no command string left to disagree about.
[`verification_gate.py`](../../scripts/harness-gates/verification_gate.py) remains as a tripwire that
warns when the real gate isn't installed, and as the shared home of the record-binding rules.

**The record binds to the diff.** A record must NAME every risk-triggering path in the staged set,
carry non-empty evidence, and be dated inside a freshness window — and it is read from the git
**index**, not the worktree, so staging a broken record and repairing it on disk cannot buy a pass.
(That inversion was real: validating the worktree while committing the index let an empty record land.)

**Honest limits.** This is a *seatbelt*, not a containment wall.

- It fails **open and loud**: a bug in the gate warns on stderr, logs the verdict `ERROR`, and allows
  the commit rather than locking you out of your own work — and the session watchdog counts those
  errors, so a broken gate cannot masquerade as a passing one. `"fail_closed": true` opts into
  block-on-error.
- It cannot confirm that the review a record *describes* actually happened. A binding record is strong
  process evidence, not proof of review.
- `git commit --no-verify` skips any commit-msg hook, and **merge commits are exempt** (a merge's
  staged diff is the union of the branch, and each constituent commit was gated at its own boundary —
  so merging a branch whose commits were themselves ungated inherits that gap). Both are explicit,
  visible acts. The genuinely *silent* class — git never runs `commit-msg` for cherry-pick, revert,
  rebase, or `git am` — is closed one boundary out: `pre-push` re-scans every outgoing commit with
  the same rules, and `pre-applypatch` covers `git am` at apply time.

See [`../../scripts/harness-gates/README.md`](../../scripts/harness-gates/README.md).
