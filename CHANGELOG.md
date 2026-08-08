# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/), and the project aims to follow semantic versioning.

## [0.9.0] — 2026-08-08

**The autonomy release.** Unattended runs exist now — and only inside walls that are measured,
not believed.

### Added
- **`scripts/loop/`** — the UNATTENDED layer: `run_unattended.py` is the ONLY sanctioned way to start a
  session with nobody watching. It validates its srt containment profile against hard ceilings
  (allowlist at every level; `allowRead` refused outright), scans every merge scope for a live
  `sandbox` key that could ride over the profile, strips credential-shaped env vars before the
  sandbox ever sees them, and MEASURES containment twice — pre-flight and again inside the same
  invocation that execs the real session — with deterministic non-model children writing to
  multiple denied surfaces plus one allowed one (a fully-starved session must not read as
  contained). Any failure REFUSES; it never warns-and-runs.
- **The negative-control gate** — the launcher also refuses unless `loop_sandbox_test.py` has
  recently proven, on this machine, that the verifier CAN fail (a fresh green
  `docs/status/loop/injection-selftest.json`; a red one revokes unattended runs). Running the
  100+-case suite is the deliberate on-ramp.
- **Portability by construction** — the containment profile carries a `{UID}` token expanded at
  every launch from the deny-written source; a literal uid was a machine fingerprint that would
  have read as false containment anywhere else.
- **`scripts/learning/capture_on_session_end.sh`** — the SessionEnd capture hook shim: the memory
  loop's wiring, no longer adopter homework. Never blocks a session (exit 0 unconditionally, log
  not context); `LEARNING_CLOUD_CAPTURE=0` kill switch. Its suite (`cloud_capture_test`) ships
  with it, closing 0.8.0's recorded exclusion.
- **Pre-push new-branch fix** — pushing a new branch now computes its outgoing range against the
  TARGET remote's freshly fetched refs instead of a possibly stale tracking ref, which had flagged
  months of already-pushed history as unvouched. Regression-locked both ways in `push_gate_test`.
- `docs/strategies/known-good-differential-and-yokoten.md` — the strategy card the loop layer's
  own srt adoption came from.

## [0.8.0] — 2026-08-07

**The memory system.** The full learning loop ships: capture → scrub (with audit evidence) →
distill → recall — every stage gated, tested, and honest about absence.

### Added
- **`learning-system/learning_manager.py`** — Claude Code transcript capture with payload-policy
  scrubbing, plus the two-step backfill gate: bulk re-capture is REFUSED until the scrubber has a
  recorded clean streak on live batches (`scrub_audit.py` writes the evidence; the gate reads it).
- **`learning-system/scrub_audit.py`** — presence-canary + absence-scan audit over captured notes:
  a planted canary must be caught, and every residual secret-shaped string must be explained.
- **`learning-system/distill.py`** (+ 34-case suite) — the Reflector: a no-tools local model reads
  one captured session and proposes at most 5 cited lesson-atoms, schema-validated (off-shape is
  rejected, never repaired), re-scrubbed, and written as `status: candidate` — promotion stays a
  human act. A second pass proposes owner-Lexicon candidates into the Quarantine; the pipeline
  structurally cannot edit the Lexicon it feeds (tested).
- **`learning-system/rag.py` upgrades** — hybrid BM25+RRF retrieval with per-file diversity caps
  and retrieval budgets (whole chunks only, drops are named); per-role recall profiles read from
  `model-roles.json`, NEUTRAL at birth (empty weights change nothing — proven bit-identical on the
  canonical golden set) so tuning is an explicit owner decision, never a default.
- **Propagation alarm** (`scripts/check-harness.py`) — live elevation-queue items older than 14
  days FAIL the check ('elevation-ok' dated declines opt out); **`/librarian-drain`** documents the
  drain. A stalled knowledge-flow mechanism now fails loudly instead of sitting quietly.
- **Memory-capture watchdog** (`scripts/harness-gates/session_gate.py`) — a failed or stale
  SessionEnd capture surfaces at every session start with the actual exception line.
- **`docs/design/vault-contract.md`** — the vault-root contract: canonical folders, the two note
  formats, the promotion gate, refresh cadences. Deploy a copy at your vault root.
- **`docs/harness/owner-communication-protocol.md`** — the owner-communication pattern
  (absolute-word check, read-back on dense prompts, the non-literal Lexicon).
- **`docs/strategies/two-cell-test-for-absence-claims.md`** — the strategy card the audit design
  is built on.

### Notes
- The founder dashboard view of this memory (Memoria) remains private infrastructure; the engine
  is what ships. Eval RECORDS are per-project evidence and never ship — `rag_test.py` skips those
  checks where the records are absent (and says so).

## [0.7.0] — 2026-08-06

**Four controls that were wrong about their own subject, plus a config key whose documentation told
you to disable your own gate.** The reasoning — what was found and why it probably applies to you —
is in the README's *How this changed, and why*; this entry is the mechanical record.

⚠️ **Read this before upgrading if you have set `risk_patterns`** in `.claude/harness-gates.json`.
You have been running with **only** those patterns. After this release your gate will start firing on
paths it had stopped seeing, which from inside your repo looks like a regression and is the fix.

⚠️ **0.6.0's asterisk is lifted.** That release disclosed a suite whose verdict depended on machine
load and said it was still being repaired. It is repaired here — and the disclosure understated it.

### Fixed

- **The flaky judge — a suite reporting the machine's load as the code's state.** Sixteen wall-clock
  deadlines were sized for one interactive session on an idle machine; a local fixture fetch went
  0.133s solo to 4.734s under 6× load, past a 5s deadline. **The second direction is worse: 24 of a
  mutation campaign's 111 "kills" were this suite reddening on mutants it never caught, making the
  honest score 64.0% rather than the 85.6% cited as evidence.** Fixed as a SET — a partial fix was
  measured to backfire, scoring 30 of 32 runs red as the flake migrated to deadlines nobody had
  inspected. A scale factor now applies to all sixteen, clamped so it can neither shorten a
  reference fetch nor hand a session hook an unbounded deadline. Production behaviour is
  byte-identical at the default.
- **`risk_patterns` now WIDENS the built-in defaults instead of replacing them.** The shipped config
  said "Add project-specific paths here to WIDEN"; the code replaced. Setting the key silently
  removed `.env`, `secrets/`, `.claude/`, `settings.json`, `hooks/`, `scripts/git-hooks/`,
  `scripts/qas/`, `auth`, `credential`, `migration`, `deploy` and `billing` from the risk list.
  Resolution now lives in one function used by every call site.
- **A risk pattern that does not compile is an error, never a skip.** Both matchers did
  `except re.error: continue`, so an all-malformed list matched nothing and the gate wrote the
  verdict `pass` — indistinguishable from a clean commit and counted as healthy by the session
  banner. Compilation now raises, routing a typo to your declared `fail_closed` policy.
- **Two detectors that fired on honest work.** A model-identifier check read case labels such as
  `C10a/C10b` in ordinary comments as hardcoded ids — it blocked commits twice in one day, and both
  times the repair applied was to reword the English. Now structural (a real id carries a family of
  three or more consecutive letters before its first separator): 8/8 true positives, false positives
  4 → 0. Separately, a suite asserted an exact case count, so **adding** tests failed the build with
  "coverage SHRANK"; it is a floor now, and passing above it asks for the floor to be raised in the
  same commit.

### Added

- **Trace provenance — `real` vs `fixture`, and a run id per process.** 140 of 246 rows in one month
  were a single suite run twice, and nothing on a row said so; a retrospective counting rows counts
  how chatty a producer is, not how often the system acted. A row emitted from an entry point *named*
  like a suite is stamped `fixture` whether or not anyone remembered — because remembering is what
  had failed. Measuring it found three suites emitting untagged that no review record had named.
  Only the exact string `real` counts as real, so a typo under-counts (visibly) rather than
  over-counts (invisibly).
- **The validation set is watched.** Deleting an entry from `.claude/qas-verify.json` made a failing
  suite disappear behind a smaller "N/N passed", and nothing compared the lists. Four verdicts now:
  narrowed, deleted, unreadable, and *not compared* — the last kept distinct so it can never render
  as "compared, fine". **Additions are deliberately silent**: a control that fires on routine honest
  work is one that gets switched off.
- **Four more paths demand a verification record** — the evaluator harness, the secret scanner, and
  the publish machinery among them: code that judges natural input must carry a real-input
  denominator, not a self-authored corpus.
- **`risk_patterns_replace`** — opt-in narrowing, by name, alongside a non-empty `risk_patterns`.
  The defect above was never that narrowing existed; it was that narrowing was the silent default of
  a key documented as additive. `true` with an empty list falls back to the defaults rather than
  disarming the gate.

### Changed

- The shipped `.claude/harness-gates.json` documents `risk_patterns` and `risk_patterns_replace`. It
  documented every other key and never these, so an adopter's only route to them was the source.

## [0.6.0] — 2026-08-05

**The complete-harness release gains its learning loop, and the gates are hardened against a defect
class that had recurred four rounds running.** The reasoning behind all of this — what was found and
why it matters to you — is in the README's *How this changed, and why*; this entry is the mechanical
record.

### Added

- **`scripts/learning/`** — the prediction stream. A change records what its author *expects* to be
  true afterwards; harvesting banks it; resolving it against what actually happened is a first-class
  operation. Stored as SQLite with a git-tracked JSONL snapshot, so the history is reviewable with
  `git log` like everything else here. Ships scope-reduced on purpose: the curator banks failure
  classes and strategy cards, and nothing more. Machinery the stream has not yet earned was deleted
  rather than shipped dormant.
  ⚠️ **The automatic trigger does NOT ship.** In the canonical repository a `post-commit` hook calls
  `loop.py harvest` after every commit; that hook is dominated by private infrastructure and stays
  out, so **in this artifact the store is hand-driven** — run `python3 scripts/learning/loop.py
  harvest` yourself, or wire your own `post-commit`. Every shipped branch has a shipped switch and
  the session banner reports the store's state, but an adopter who writes `expectation`s and never
  harvests banks nothing. Said here rather than discovered later.
- **`docs/harness/failure-classes.example.json`** — a starter registry of three generic failure
  classes for the new `failure_class` record field. Their `check`/`teeth` fields are deliberately
  `null` with a note explaining why: a plausible-looking check id would fail `check_failure_classes()`
  the moment you adopt it. It is also the file the curator's own test hashes to prove it never
  writes what it reads.
- **The verification record gains two required fields** — `expectation` (what you predict will be
  true, ≥12 printable characters) and `failure_class` (an existing `FC-NNN` when a check that existed
  did not fire, `{"new": "…"}` which must land in the registry in the same commit, or an explicit
  `"none"`). Omission fails the gate. `docs/status/verification/example.json` ships valid as copied.
- **A static signature assertion** in `gate_test.py`. It asserts the *shape* of the shared validator
  rather than its output, because the regression it guards is invisible to every behavioural test:
  reverting the fix leaves all suites green until some future caller trips over it.
- **Worktree integrity around the suite run** (`scripts/qas/run_suites.py`) — every git-tracked file
  is content-hashed before the first suite and after the last; any change outside an explicit
  allowlist is a hard failure naming the files. The property "a test may not write the repository"
  now lives above the tests rather than inside one of them.

### Fixed

- **Permissive defaults on check-governing parameters.** `detector_hits` and `classes` defaulted to
  `None`, which meant *skip this check* — so a caller that forgot one silently disabled it. Both are
  now required keyword arguments; a deliberate skip must pass a `SkipCheck("reason")` sentinel, and
  that reason is printed in the verdict. A skipped check can no longer look like a passed one.
- **The push boundary ignored detector paths entirely**, leaving the real-input requirement
  unenforced on exactly the paths that boundary exists to backstop. Both git boundaries now resolve
  risk through one shared function.
- **The done-verifier kept a private judge** that accepted records the commit gate refused —
  future-dated (its freshness test went negative, so such a record never expired), with empty checks
  and empty evidence. It calls the shared validator now; `/qas-gate` is correspondingly stricter.
- **The record-path predicate existed at four sites and was pinned at none.** One definition
  (`verification_gate.is_record_path`), four callers, a refusal case and a control case at each.
- **A regression test that could not fail**, guarding a bug that overwrote the project's own
  knowledge store from a fully-overridden invocation. The `--db` override that made it reachable is
  deleted; every learning-layer path now derives from one `Store(root)`, so an overridden root cannot
  address the real repository at all.
- **The learning health banner keyed on a git-ignored file**, so it was mute in the shipped state and
  on every fresh clone. It reads the tracked snapshot and prints four distinguishable states —
  not adopted, adopted-but-empty, adopted-with-counts, unreadable.
- **Harvest was not idempotent under `git commit --amend`** (it keyed on the commit sha), inflating
  every count derived from the stream. Keys on the record path and a hash of the expectation now.
- **The mandatory expectation floor counted characters, not content** — twenty zero-width spaces
  satisfied it. It counts printable, non-whitespace characters, unicode-aware, in both the gate and
  the store.

### Known limits added to the README

The load-sensitive suite that can report a false failure on an unchanged tree, and an explicit
statement of what these controls assume: forgetfulness, not malice.

## [0.5.1] — 2026-08-02

**Two config-driven controls that reported success over work they never did.** Both grafted from a
consumer project (prove-then-generalize) that hit them the same day. Neither is a new capability;
both are the honest version of a claim an existing control was already making.

### Fixed — the template back-port path itself, two bugs

- **A missing `rule-owners.json` killed the whole `outgoing` command.** `_path_owner()` documented
  skip-if-absent but routed through `load_json()`, whose `die()` raises **SystemExit** — which
  `except Exception` does not catch, because SystemExit derives from BaseException. So any project
  that had not adopted the registry could not run `outgoing` at all. Reads the file directly now.
  *(This fix was authored 2026-07-25 and has been STRANDED on an unmerged branch ever since; see
  the next item for how it was found.)*
- **Back-port branch names collided, and the obvious unblock destroyed work.** `backport-dir` used
  ONE fixed name per project — `backport/<project>` — forever. The first back-port claimed the
  name; every later one was rejected non-fast-forward, and the reflex fix, `--force`, **overwrites
  the earlier back-port**. The destructive action is precisely the one that makes the error go
  away. This is not hypothetical: it is how the stranded fix above was discovered, 8 days late,
  when the next back-port could not push.
  Two changes: `backport-dir` now takes an optional suffix (`backport-dir 2026-08-02`) so each
  back-port gets its own branch — the caller supplies it, since this script must stay
  deterministic and never call `Date.now()`; and it now **reports every earlier back-port branch
  from this project that is not merged into the default branch**, because otherwise the only way
  to learn a back-port never landed is to collide with it. A back-port is done when it MERGES, not
  when it is pushed.

### Fixed
- **`scripts/check-harness.py` — the model-id sweep read GITIGNORED files.** Its globs walk the
  filesystem, so the check inspected build output, local exports and scratch data, and reported
  "problems" nobody can fix by editing the repo. In the source project it flagged a hardcoded model
  id that was in fact an item UUID inside a gitignored export of the owner's own private data.
  Scanning is now restricted to files git considers part of the repo.
  ⚠️ **The wrong first fix is documented in the new `_repo_file_set()` docstring on purpose.**
  Restricting to `git ls-files` (TRACKED only) is the obvious repair and it is WRONG — the
  rule-owner mutation proof went red immediately, because it plants violations in NEW files, which
  are untracked by definition, so three cases that MUST fail started passing. The correct set is
  **not-gitignored**, not **tracked**: an uncommitted file is one `git add` from shipping. Verified
  here — all 14 drift classes still caught with the filter in place.
- **The task-tracker sync helper built tags from raw source strings.** A `status` field
  documented as a short vocabulary carried whole sentences in practice, so ClickUp rejected entire
  tasks with `TAGS_025: Tag(s) are not valid` — **nine items never reached the owner's cockpit
  while the run printed a mostly-successful summary.** Tags now derive from the leading token only,
  slugged and capped; the full status was always in the task description. Generic to any
  config-driven exporter mapping free-text source fields into a constrained remote vocabulary: a
  field documented as an enum is not an enum until something enforces it, and the exporter is the
  wrong place to discover that.
- The task-tracker sync helper no longer names a specific consumer project in its header
  ("zero project-specific logic") — a leak from an earlier back-port.

## [0.5.0] — 2026-07-30

**The who-checks-the-checkers release.** 0.4.0 shipped the complete harness, and then a month of
work went at one question it could not answer: *how does a session know the gates it is running are
still the gates you wrote?* Nothing here is a new feature bolted on — most of it is the honest
version of claims the previous release was already making.

### Added
- **The evaluator tripwire, with teeth** (`scripts/harness-gates/evaluator_tripwire_test.py`, 87
  mutation cases against real bare git remotes). The tripwire code itself shipped in 0.4.0 inside
  `session_gate.py` **with no suite at all** — untested enforcement, which is the shape this
  project exists to refuse. Every case weakens the mechanism on purpose and checks a case goes red.
  Coverage is measured by line, not asserted: the suite grew from 50 cases to 87 after
  instrumentation showed that a branch 76 passing cases *claimed* to cover was never once executed.
- **The push-time manifest writer** (`scripts/harness-gates/write_evaluator_manifest.py`). The
  shipped `pre-push` hook has always called it by name; until now it was not in the distribution,
  so the tripwire's offline reference could never be written. Warns, never blocks.
- **Executed teeth for the consistency checker** (`scripts/harness-gates/check_teeth_test.py`, 19
  cases). `check-harness.py` shipped in 0.4.0 checking everything except itself.
- **The canonical verdict table** (`docs/harness/verdict-vocabulary.md`). Both the vocabulary drift
  check and its suite shipped in 0.4.0 reading a file that was not in the distribution, so the
  check was inert in every adopting repo. It is now operative.
- **Three method cards** in `docs/strategies/`: appraising generated findings like studies (how to
  weigh a review another agent produced), no unfalsifiable confirmation (a success report and a
  check that never ran look identical), and testing the upgrade path rather than the end state.

### Changed
- **The green lock now requires a positive vouching, not merely the absence of a contradiction.**
  A fetched reference that cannot be affirmatively matched prints a plain factual comparison
  instead of a clean bill of health. Projects with no pinned remote lose the reassuring line — that
  is the point: it was reassurance the mechanism could not back.
- **The verdict no longer states anything it learned from an unverified source.** One banner path
  could assert what the reference declared while reading it from a repository substituted moments
  earlier. A reporter must not launder an attacker's input into a statement of fact.
- **Severity no longer inverts with the completeness of the attack.** Dropping one watched path
  reported loudly while deleting the whole declaration reported as a mild "not configured" nag, and
  deleting the config too produced total silence. Deletion is now read as deletion; a project that
  genuinely never adopted the mechanism still reads as quiet non-adoption.
- **The remote itself is pinned.** The reference is compared against `origin/main` as freshly
  fetched rather than the local tracking ref (which a session can rewrite), and the resolved remote
  URL is recorded and printed, so changing *which remote origin is* no longer forges the reference
  without touching a watched file. See **Honest limits** in the README for what this pin does and
  does not cover — it covers the URL string, not where that URL resolves.
- **`.claude/qas-verify.json` now names every mutation/behaviour suite in the distribution, plus the
  secret scanner (14 entries, was 10).** The suites it omitted were not failing; they simply were not
  checked, and nothing said so. `scripts/secret-scan.sh` is the sharper case: SECURITY.md names it as
  a control and two shipped git hooks invoke it, and it shipped with no suite and no entry here.
  Every command was executed from a freshly built copy and observed to exit 0 — and because
  observing exit 0 cannot distinguish *verified* from *verified nothing*, the file now also records
  each suite's case COUNT, states plainly that `check-harness --registries-only` is close to a no-op
  until you adopt the patterns it checks, and enumerates the six shipped commands it leaves out with
  a reason for each. One of those exits 0 having measured nothing on a machine with no credential
  files; that is now written down rather than counted as a pass.
- **`scripts/secret-scan.sh` reports its denominator, and refuses to pass having scanned nothing.**
  It is named as a control in SECURITY.md and invoked by two shipped hooks, and it used to exit 0
  silently in three distinct "scanned nothing" cases — outside a git repo, in a repo with nothing
  tracked, and on an empty staged set. `set -euo pipefail` did not catch it, because `git ls-files`
  runs in a process substitution whose failure never reaches the loop. A missing repository or an
  empty `tracked` audit is now **exit 2**, a precondition failure distinct from both clean (0) and
  findings (1), and a clean run prints how many files it examined.
- **The publication tripwire that generates this distribution now scans what it used to skip.**
  Non-UTF8 files are matched as bytes, wide encodings are decoded explicitly, file and directory
  NAMES are part of the match surface, matching is whole-file so a token split across a line wrap
  cannot hide, symlinks are refused rather than silently not descended, and the post-build
  verification pass FAILS on leftover runtime state instead of deleting it and reporting success.
  Each of those six was a way a real leak passed a clean check; each now has an executed case that
  proves the check fires.

### A note on internal reference codes
Comments and docstrings here cite the maintainer's own records by short code — `ADR 0011`, `D13`,
`FC-003`, `O1`, `TC-1`. Those documents are not published, so the codes do not resolve for you.
They are kept deliberately, as provenance markers rather than links: they say "a recorded decision
sits behind this line". An attempt during this release to rewrite them into descriptive titles was
reverted, because it made 144 substitutions that damaged prose, collapsed a comparison table into
four identical rows, and — by spelling the titles out — disclosed considerably more about the
unpublished corpus than the opaque codes ever did. See `CONTRIBUTING.md` for how to read them.

### Fixed
- **`trace_test.py` could not pass in this distribution.** Its call-site case read the source of an
  instrumented file that is not shipped, so the suite crashed on a fresh clone — while being named
  in the done-verifier config. It now checks the five producers that actually ship, and says so.
- **The owner's first name shipped in two test labels** in 0.4.0 (`scripts/qas/verify_test.py`,
  `scripts/bus/test_core.py`). The publication tripwire's name pattern was case-sensitive on the
  theory that a lowercase match would collide with ordinary words; word boundaries already handle
  that, and case-sensitivity is exactly how two labels got through. Pattern tightened, and the
  tightening was verified by re-planting both strings and confirming the build blocks.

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
