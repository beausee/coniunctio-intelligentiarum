# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/), and the project aims to follow semantic versioning.

## [0.4.0] — 2026-07-27

**The complete-harness release.** Release 1 shipped the gate machinery alone. The maintainer's bar
for this repository is twofold — complete enough that other minds can critique the *real* system,
and useful enough that someone with no harness at all is genuinely helped by pulling it — and one
release of gates met neither half fully. This release ships the rest of the proven system.

### Added
- **The message bus** (`scripts/bus/`) — several AI seats, one file-backed mailbox: git-versioned
  markdown messages, atomic delivery, turn control that downgrades instead of destroying speech,
  per-project seat identity from a *launch argument* (impersonation and header-forging both
  live-proven and regression-tested), an untrusted-content fence on every body, write-time secret
  scrubbing with recorded redaction counts, and flood ceilings. 50 unit tests; a dependency-free
  two-seat round trip is in the README. Includes the MCP server, the local-model seat driver
  (LM Studio / Ollama), and the cross-project identity proof.
- **The knowledge commons** (`scripts/commons/`) — shared recall across seats and projects. Write
  capability is a launch-argument permission scope; everything a seat writes lands in a
  nonce-fenced quarantine; there is deliberately **no promote() to exploit** (asserted by test);
  entries carry verified-dates and are returned `stale` rather than silently trusted. 39 tests
  against a throwaway vault, plus an MCP acceptance proof.
- **The loop layer** — `scripts/qas/verify.py`, the mechanical done-verifier (nine checks, one
  exit code; honest `NEEDS-OWNER` for judgment items — 14 mutation cases); the machine-drainable
  **away-queue** schema (`docs/status/away-queue.example.json` + validator + 8 mutation cases);
  **structured traces** (`scripts/trace/`) with OTel GenAI names that refuse message content at
  the type level.
- **The prompt guard** (`scripts/prompt-guard/`) — blocks secret-bearing prompts and secret-file
  reads locally, before transmission. Known-value matching (patterns alone measured 8.8% against
  real credentials), a 1,800-case benchmark, and a mutation suite now portable to any machine.
  Its mid-turn blind spot is documented flat, not hidden.
- **The consistency check** (`scripts/check-harness.py`) — placeholder/registry/rule-integrity
  checks that skip gracefully where a pattern isn't adopted, **plus the verdict-vocabulary drift
  check**: every verdict a gate producer can write must be one the session watchdog counts
  (4 mutation cases). Porting it here immediately caught a real drift — `disabled` verdicts were
  being logged and never counted; the watchdog now counts them.
- **The learning plumbing** (`learning-system/`: `scrub.py`, `config.py`, `rag.py`) that the bus,
  commons, and guard genuinely import — the scrubber's patterns are the measured-miss set from
  the benchmark above. The private corpus (the vault's contents) does not and will not ship.
- **Examples over values:** `model-roles.example.json` (the role-not-model rule: code names a
  ROLE; exactly one file resolves it to a model id), `.claude/qas-verify.json` pre-filled with
  every suite in this repository, `docs/status/away-queue.example.json` with fictional items.

### Changed
- README rewritten around the full system: plain-language section first for each piece (bus,
  commons, loop layer, guard), runnable commands throughout, limits stated flat.
- The session watchdog counts `disabled` verdicts (see above) — a committed gate opt-out is
  legal but now visible, never silent.
- `check-harness.py` checks skip (rather than fail) on trees that haven't adopted local models
  or the rule registry — so it runs clean out of the box here.

## [0.3.0] — 2026-07-27

**Release 1 as it should have shipped.** The 0.2.0 build below was held before publication: a
cross-project audit (two private projects reviewing each other's copies of these gates) found five
defects in the enforcement machinery. This release ships them fixed, with the regression tests that
keep them fixed.

### Fixed
- **Deletions are gated.** `--diff-filter=ACMR` exempted deletions on the theory that "a deleted
  file cannot carry a risk" — backwards: deleting an access-control file, a hook, or the gate's own
  config IS the risky edit. A delete-only commit used to log "nothing staged" and pass.
- **The commit that disables the gate is itself gated.** Removing or switching off
  `.claude/harness-gates.json` used to disarm the gate before it looked; it is now a forced risk
  trigger judged under the config in force at HEAD, so opting out is always possible but never
  invisible or unvouched.
- **One verdict vocabulary.** The gate log's verdicts are named constants shared by every producer
  and counted by the session watchdog; a crashed-but-allowing gate logs `FAIL-OPEN` (surfaced as
  "commit went UNEXAMINED"), distinct from `ERROR` (crashed and blocked). Previously a verdict
  spelling mismatch made real blocks invisible to the health banner.
- **The hook shims are self-gated.** `scripts/git-hooks/` is in the default risk patterns; editing
  the wrapper that invokes the gate needs evidence like any other risk path.

### Added
- **The push boundary** (`scripts/harness-gates/push_gate.py` + `pre-push` wiring). Git never runs
  `commit-msg` for cherry-pick, revert, rebase, or `git am` — git facts, not fixable bugs. Every
  OUTGOING commit is re-checked at push with the same rules (freshness measured against each
  commit's own date; a record may arrive later in the same push, so cherry-picked history is
  repairable without rewrite). `pre-applypatch` covers `git am` at apply time. The docs' earlier
  claim that `--no-verify` was the only skip is corrected everywhere it appeared.
- **Push-gate test** (`scripts/harness-gates/push_gate_test.py`) — real repos, real pushes to a
  local bare origin; the cherry-pick and shim-sabotage ranges are proven REFUSED.
- **README rewritten** — plain-language description first, quickstart up top, technical detail
  after, limits stated flat.

## [0.2.0] — 2026-07-26 *(built, held before publication — superseded by 0.3.0)*

**Release 1 — the first generated release.** From here on, this repository is a generated artifact of
the private canonical harness: each release is scrubbed, gate-checked, and published as a fresh
snapshot (fresh root commit per release — the private history never migrates). See
[`CONTRIBUTING.md`](CONTRIBUTING.md) for how contributions flow back.

### Added
- **Commit-boundary gate** (`scripts/harness-gates/commit_gate.py`) — enforcement moved from the
  `PreToolUse` command-parser into a git `commit-msg` hook that reads the staged set directly from
  git, deleting (not patching) the command-obfuscation bypass class. Agent-independent: the gate
  holds under any orchestrator, or none.
- **Diff-binding (anti-rubber-stamp)** — a verification record must now NAME every risk-triggering
  path in the staged set, carry non-empty evidence, sit inside a freshness window, and is read from
  the git *index* (not the worktree), so a record can't be staged empty and repaired after.
- **Commit-gate test** (`scripts/harness-gates/commit_gate_test.py`) — proves the commit-msg gate
  against a real throwaway git repo, including the index-read and binding rules.
- **Git hook shims** (`scripts/git-hooks/`: `commit-msg`, `pre-commit`, `pre-push`) + the
  **secret tripwire** (`scripts/secret-scan.sh`) they call: high-confidence secret patterns blocked
  at commit and at push.

- **Mutation tests for each enforcement defect class** — the suite now proves the *observable*
  consequence (what the log records, what the watchdog counts, what stderr shows), and each case was
  verified to FAIL when its defect is reintroduced. A defect that ships silently is the thing being
  tested against.
- **Verification-record example + schema** (`docs/status/verification/example.json`, documented in
  `CONTRIBUTING.md`) — a contributor's first gated commit now has a documented way through, and a
  test asserts the shipped example actually satisfies the real gate.
- **Recall index seed** (`docs/status/known-patterns.md`) — the always-on index the session hook
  injects, previously advertised but not shipped.

- **Merge-delta gating** — a merge is no longer exempt wholesale. The gate reconstructs the
  mechanical merge result (`git merge-tree`) and gates whatever is staged beyond it, so content
  authored during a merge (conflict resolutions, or anything simply added before committing) is
  checked like any other change; if that result can't be computed it gates the full staged set.
  Merge log lines now state which of the two happened.
- **Runnability checks** — every "is the gate installed?" signal now tests the execute bit, not mere
  file presence: git silently ignores a non-executable hook, so a repo could look gated and not be.
  The session hook repairs the bit and announces it; all three health signals report DOWN otherwise.
- **`docs/status/known-patterns.md`** seed and a non-expiring `example.json` (its date ships as an
  obvious placeholder rather than a real date that rots into "10 days old").

### Changed
- The gate reads **its own config from the committed tree**, not the worktree — an untracked local
  edit to `.claude/harness-gates.json` no longer disables enforcement silently, and a committed
  opt-out is logged as `disabled` instead of leaving no trace.
- The stale-repertoire watchdog **can actually fire** (it compared a date against a git revision, so
  its nag was unreachable for its whole life).
- `verification_gate.py` is now a **tripwire + library**: with the commit-msg gate installed it defers
  to git; without it, it **warns** and falls back to the legacy parser as a transition net.
- **Fail-open is now loud and honest.** An erroring gate warns on stderr and logs verdict `ERROR`
  (it previously logged `pass` silently, making a broken gate indistinguishable from a passing one),
  and `fail_closed` defaults to **false** — the documented seatbelt posture — with `true` as the
  explicit opt-in to block-on-error.
- **The watchdog can see the shipped gate.** It counts the commit-msg gate's verdict tokens, so a
  real block is reported as a block and overrides stay countable (they were logged as `pass`,
  silently disabling the override-abuse counter).
- **The `pre-commit` / `pre-push` shims warn instead of bricking commits** when `secret-scan.sh` is
  absent — the same defensive contract `commit-msg` already had.
- Both gates now agree on the record freshness window (3 days; they differed by 11).
- Merge-in-progress detection uses `git rev-parse --git-path`, so it works in worktrees and
  submodules where `.git` is a file.
- **Honest-limits sections rewritten to match the code**: the merge exemption is disclosed, the
  fail-open behavior stated correctly, and the "future work" language removed from
  `docs/design/enforcement-not-prose.md` (which still described the replaced architecture).
- `session_gate.py` **self-heals `core.hooksPath`** on a fresh clone, so the commit gate activates
  without a manual step.
- Strategy cards (`docs/strategies/`) refreshed to the canonical versions.
- README / SECURITY reconciled to the above — diff-binding is shipped, no longer "future work".

## [0.1.0] — never published

Prepared but superseded before release; its contents are folded into 0.2.0 above and listed here for
provenance only.

First public release — the harness core, extracted from a working private system.

### Added
- **Verification gate** (`scripts/harness-gates/verification_gate.py`) — a `PreToolUse` hook that
  blocks a risk-triggering `git commit` lacking an evidence record. Commit detection is hardened
  against alias / quote-split / simple-variable evasion.
- **Session gate** (`scripts/harness-gates/session_gate.py`) — a `SessionStart` hook that injects the
  recall index + the strategy repertoire index, and runs health/stale watchdogs.
- **Gate test** (`scripts/harness-gates/gate_test.py`) — proves the gate against a real throwaway git
  repo, not mocks.
- **The strategy repertoire** (`docs/strategies/`) — eight seed strategy cards + capture/recall.
- **Design notes** (`docs/design/`) — enforcement-not-prose, memory-and-recall, strategy-repertoire,
  and why-tests-pass-but-tools-are-weak.
- Operating contract (`AGENTS.md`), Claude Code adapter (`CLAUDE.md`), and example configuration.
