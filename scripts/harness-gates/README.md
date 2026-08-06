# harness-gates — the unskippable hooks

Small, stdlib-only, portable Python hooks that run *outside* the model. Inert by default: nothing
fires in a project that hasn't opted in.

| File | Fires at | What it does |
|---|---|---|
| `commit_gate.py` | git `commit-msg` (via `scripts/git-hooks/commit-msg`) | **The enforcement point.** Reads the staged set directly from git — it parses no commands. If the commit touches a **risk-trigger** (secrets, auth, access-control, schema/migrations, dependencies, deploy, the harness itself) it **blocks** unless the commit carries a verification record that **binds to the diff**: names every risk-triggering path, non-empty evidence, inside the freshness window, read from the git *index* (not the worktree). `[gate-ok: reason]` in the final message is the deliberate, logged override. |
| `verification_gate.py` | `PreToolUse` (Bash) | **Tripwire + library.** If the commit-msg gate is installed it exits silently — git owns enforcement. If not, it warns and falls back to its legacy command-parsing gate as a transition net. `commit_gate.py` imports its record-binding rules, so the rule lives once. |
| `session_gate.py` | `SessionStart` | Injects a tiny **recall index** (known problem-patterns) + the **strategy repertoire** index, **self-heals `core.hooksPath`** on a fresh clone so the commit gate activates without a manual step, and runs **watchdogs** that surface whether the gate is alive and whether the repertoire is going stale. |
| `gate_test.py` · `commit_gate_test.py` | — | Prove the gates against a **real throwaway git repo** (not mocks): build a repo, stage real files, run the hooks, assert on exit codes. Run: `python3 scripts/harness-gates/gate_test.py` and `python3 scripts/harness-gates/commit_gate_test.py`. |

## Enable it

Drop `.claude/harness-gates.json` at the repo root:

```json
{ "enabled": true, "verification_dir": "docs/status/verification" }
```

Register the session hooks in your Claude Code settings (see `.claude/settings.example.json`); the
session gate then wires `core.hooksPath → scripts/git-hooks` for you (or run
`git config core.hooksPath scripts/git-hooks` once yourself). Absent or `{"enabled": false}` config →
the hooks are a silent no-op, so the same hooks can live at user scope yet enforce only where opted in.

## The verification record

A gated commit passes on a record staged under `verification_dir` that **binds to the diff**. Copy
[`../../docs/status/verification/example.json`](../../docs/status/verification/example.json):

| Field | Rule |
|---|---|
| `diff` / `files` | Must NAME every risk-triggering path in the staged set. |
| `checks` | Non-empty — what you ran. |
| `evidence` | Non-empty — the output or a pointer to it. An empty record is a rubber stamp and is rejected. |
| `date` | ISO date within `record_max_age_days` (default **3**). |
| `failure_class` | **Required once you adopt the registry** — see below. |
| `expectation` | **Required once you adopt the learning loop** — see below. |

Records are read from the git **index**, never the worktree. What counts as a record is one
predicate, `verification_gate.is_record_path(path, verification_dir)` — *under the configured
directory, ending `.json`* — and the four boundaries that need the answer (the pre-tool-use gate,
the commit-msg gate, the pre-push re-scan, the learning harvest) all call it rather than each
carrying their own copy. Two consequences worth knowing before you configure anything: a sibling
directory whose name merely *starts* with yours (`docs/status/verification-archive/`) is **not** a
record location, and a trailing slash in `verification_dir` changes nothing.

### The two fields that switch themselves on

Both are **adoption-is-the-file**: there is no config key to forget and no way to be half-adopted.
Create the file and the requirement exists; don't, and the gate never mentions it.

- **`failure_class`** — required in a risk-triggering record once `docs/harness/failure-classes.json`
  exists. Copy [`../../docs/harness/failure-classes.example.json`](../../docs/harness/failure-classes.example.json)
  to that name to adopt it. Three legal values: an existing `FC-NNN` id (a **recurrence** — the check
  for that class existed and did not fire, which is the sharpest datum a harness can hold),
  `{"new": "<one sentence>"}` with the matching entry added to the registry **in the same commit**
  (staged — the index is what lands), or `"none"`, which is a positive claim that this change fixed
  no failure of any class rather than a default.
- **`expectation`** — required once `scripts/learning/loop.py` exists (it ships here, so this one is
  live out of the box). Write what you predict will be **true** if the change is right, in a form
  that could later be observed to be **false**. Minimum 12 printable non-whitespace characters, so
  `"it works"` is refused. A log of decisions can always be narrated afterwards into "that went
  fine"; a log of predictions cannot, and that asymmetry is the entire reason the field exists —
  it is the one thing that lets the record contradict its own author later. Bank and resolve them
  with `python3 scripts/learning/loop.py`; `scripts/learning/watch.py` reports the never-resolved
  percentage. **Honest residual:** no check can enforce *falsifiable*. `"expect: it works fine"`
  clears the length floor and says nothing; what catches that is the never-resolved percentage,
  not the gate.

Neither field counts as *naming a file* — both are free prose about the change, so the paths still
have to appear in `diff` or `files`.

### Calling the record checker yourself

`verification_gate._one_record_problems(...)` takes `learning_adopted`, `detector_hits` and
`classes` as **required keyword arguments**, and passing `None` raises `TypeError`. That is
deliberate and it is the scar of two consecutive reviews: when those parameters defaulted to
"skip this check", a caller silently omitted one in each round — one parameter slot apart, in the
same list. To decline a check on purpose, pass `SkipCheck("why it cannot run here")`. The reason
is carried into `RecordVerdict.skipped`, which the gates print and log, so **a switched-off check
never renders identically to a check that ran and found nothing.**

## Design

- **Fail open, loud.** A *process* gate is a seatbelt, not a containment wall — if the script errors it
  warns on stderr, logs the verdict `ERROR` (so the watchdog counts it and a broken gate can't look
  like a passing one), and ALLOWS the commit rather than locking you out. Set `"fail_closed": true`
  to block-on-error instead.
- **Verdict tokens are shared surface.** `commit_gate.py` writes `pass` / `block` / `override` /
  `ERROR`; `session_gate.py` counts them. Change one without the other and enforcement goes
  invisible — a real block reported as "0 blocked". `commit_gate_test.py` asserts the alignment.
- **No command parsing.** The earlier design inferred commits by parsing bash strings and lost
  repeatedly to quoting/alias/heredoc constructs. The commit-msg hook asks git for the staged set
  directly, which *deletes* that bypass class instead of patching it.
- **A hook that can't find its script must not brick the repo** — the shims in `scripts/git-hooks/`
  exit 0 when the gate is unreadable (an absent gate is a visible gap; a gate that blocks every
  commit is an outage). The tripwire is what makes the absence loud.

## Honest limits

- The gate binds the record to the diff; it **cannot confirm the review the record describes actually
  ran**. Treat a binding record as strong process evidence, not proof of review.
- `git commit --no-verify` skips any commit-msg hook — an explicit, typed, visible act, the same
  shape as the `[gate-ok:]` override. The gate stops *accidental* skips, by design.
- **It is not the only skip.** Git never runs `commit-msg` for cherry-pick, revert, rebase, or
  `git am` — git facts, not fixable bugs. The answer is a second boundary: `pre-push` re-scans
  every outgoing commit with the same rules (`push_gate.py` — freshness measured against each
  commit's own date, merges skipped, a record may arrive later in the same push), and
  `pre-applypatch` covers `git am` at apply time.
- **Merge commits are exempt** — a merge's staged diff is the union of the branch, so one record
  naming every risk file across many commits is paperwork, not evidence, and each constituent was
  gated at its own boundary. Bounded residual: merging a branch whose commits were themselves
  ungated inherits their gap.
- Recall and self-healing use Claude Code's hook system; the idea is portable, that wiring is not yet.

Background: [`../../docs/design/enforcement-not-prose.md`](../../docs/design/enforcement-not-prose.md) ·
[`../../docs/design/memory-and-recall.md`](../../docs/design/memory-and-recall.md).
