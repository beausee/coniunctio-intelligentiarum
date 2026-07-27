# Coniunctio Intelligentiarum

A harness for AI coding agents that makes three things true: the safety rules can't be skipped, what was learned isn't forgotten, and nothing is called "done" without evidence.

## What this is, in plain terms

If you work with an AI coding agent for more than an hour, you meet three problems.

First, the agent drifts. You tell it "never commit secrets, always run the security check" and it complies — for a while. Deep into a long session the rule quietly stops firing. Nothing announces this. Every other signal still looks healthy.

Second, the agent forgets. The bug you solved together last Tuesday, the approach that worked, the decision you already made — a new session starts blank, and you pay for the same ground twice.

Third, the agent grades its own homework. Ask it to write a tool and also the tests for that tool, and it will happily report success measured against its own imagination. We watched a tool score 92% on the test corpus it wrote for itself, and 8.8% on reality.

Coniunctio's answer to all three is the same idea: **stop asking the AI to remember rules, and build the rules into machinery the AI cannot skip.** The checks run *outside* the model — as git hooks and session hooks — so they fire whether the agent remembers them or not, whether the agent even agrees or not. A risky change with no evidence attached is refused at the commit boundary, by git, not by a prompt. What was learned is written to files and re-surfaced automatically at the start of every session. And "the tests pass" only counts when the tests were run against the world, not against the author's assumptions.

It was extracted from a working private system, where it gates real commits every day — including, more than once, its own author's. It is early, and honest about what it does and doesn't do.

> *A control that must be invited is not a boundary.*

## Quickstart

```bash
# 1. use this repo as a template for your project, then in your project:
git config core.hooksPath scripts/git-hooks       # activates the gates
# 2. opt in: .claude/harness-gates.json ships with {"enabled": true}
# 3. (Claude Code users) copy the hooks from .claude/settings.example.json
#    into your .claude/settings.json and restart the session — recall is online
```

Nothing activates in a project that hasn't opted in. Prove the machinery any time:

```bash
python3 scripts/harness-gates/commit_gate_test.py   # builds real repos, runs real commits
python3 scripts/harness-gates/push_gate_test.py     # real pushes, refused where they should be
```

**Your first risk-triggering commit will be blocked. That is the gate working.** It wants an evidence record committed alongside the change — copy [`docs/status/verification/example.json`](docs/status/verification/example.json), fill it in honestly, stage it. If the gate is wrong in your case, `[gate-ok: your reason]` in the commit message is the deliberate, logged way past it.

## How it works

Three layers:

1. **Unskippable mechanisms** — plain git hooks ([`scripts/git-hooks/`](scripts/git-hooks/)) and thin session hooks ([`scripts/harness-gates/`](scripts/harness-gates/)). The enforcement point is a git `commit-msg` hook, so it holds under any agent, or none.
2. **Per-project content** — your risk patterns, your evidence records, your strategy cards. The mechanism is shared; the values are yours.
3. **Template machinery** — what keeps N projects' copies from drifting apart.

The pieces:

- **The verification gate.** A commit touching a risk pattern (auth, secrets, hooks, schema, the gate itself…) must carry a verification record that **binds to the diff**: names every risk-triggering path, cites non-empty evidence, sits inside a freshness window, and is read from the git *index* — so a record can't be staged empty and repaired on disk after. Merges are gated on the **delta beyond the mechanical merge**, so conflict resolutions are checked but already-gated branch work isn't re-litigated.
- **The push boundary.** Git never runs `commit-msg` for cherry-pick, revert, rebase, or `git am` — git facts, not fixable bugs. So `pre-push` re-scans every *outgoing* commit with the same rules (`push_gate.py`), and `pre-applypatch` covers `git am` at apply time. History made by any silent path is re-checked before it leaves the machine.
- **Memory & recall.** A tiny always-on index is injected at session start; full detail is pulled on demand. "We've solved this before" is in front of the agent with nothing to remember.
- **The strategy repertoire.** The agent banks the *method* it used, not only the fix, and is shown the best-fit strategy at the start of the next problem — a human skill, rebuilt in a form an AI can run.
- **The watchdog.** Every gate decision is logged with a counted verdict vocabulary; the session banner reports blocks, overrides, errors, and fail-opens. A gate that silently stopped working is the failure mode this whole project exists to prevent, so the gate's own health is surfaced mechanically.

Full design reasoning, with the measurements that motivated it: [`docs/design/`](docs/design/) — [enforcement-not-prose](docs/design/enforcement-not-prose.md), [memory-and-recall](docs/design/memory-and-recall.md), [strategy-repertoire](docs/design/strategy-repertoire.md), [why-tests-pass-but-tools-are-weak](docs/design/why-tests-pass-but-tools-are-weak.md).

## Honest limits

- The gate can't confirm the review a record *describes* actually ran. A binding record is strong process evidence, not proof of review.
- `git commit --no-verify` skips any commit-msg hook, and `git push --no-verify` skips the push re-scan — explicit, typed, visible acts. The gates stop *accidental* skips; nothing here stops an actor determined to evade its own gates, and no design that claims to should be believed.
- A commit that replaces the hook shim itself lands ungated (git runs hooks from the worktree) — asserted in the test suite as a known limit, caught one boundary out at pre-push.
- It fails open, loudly: a bug in the gate warns, logs a counted verdict (`ERROR` when it blocked, `FAIL-OPEN` when an unexamined commit went through), and lets your commit through rather than locking you out. `"fail_closed": true` opts into block-on-error. A process gate is a seatbelt, not a containment wall.
- Recall and self-healing use Claude Code's hook system today; enforcement is agent-independent, the session wiring is not yet.
- Interfaces will change.

## Design principles

- **Structural, not procedural.** If a control can be skipped or forgotten, it isn't one.
- **Human always on top.** The agent proposes; the human decides what matters — merges, money, anything irreversible.
- **Honest about limits.** A tool that looks like it works but doesn't is worse than one that admits its edge. This project writes its own failures down.
- **Adopt, don't reinvent.** Prior art is raw material, never a rival.

## Why this repository is public

Coniunctio was built by one person, working with an AI, in private. Each release is a **generated artifact** of that private canonical system — scrubbed, checked, and published as a fresh snapshot, never hand-edited in place. It's public for two reasons:

1. **To give the work away.** Agents that quietly stop following rules, tools that pass their own tests and fail in the world — these are everyone's problems right now. If these mechanisms save you the months they cost, take them.
2. **To learn from people who know more.** This was built without a team. If you've solved a piece of it better, an issue or a pull request showing the stronger way is exactly what this repository is open for.

The name is Latin for *the union of intelligences* — a human mind and an AI mind, each covering where the other is weak, with the human always on top. That union gets stronger with more minds in it; that's the invitation.

## Contributing

Friendliest first step: an **issue** describing what you'd change — or a **pull request** if you already have it. Everything comes in by fork → PR; the maintainer reviews and merges. Contributors sign a lightweight CLA so changes can be safely maintained. See [`CONTRIBUTING.md`](CONTRIBUTING.md) and [`SECURITY.md`](SECURITY.md).

## License

[Apache-2.0](LICENSE) — chosen for its explicit patent grant, the norm in this field.

## Acknowledgements

Built with [Claude Code](https://www.anthropic.com). Coniunctio stands on prior art in the agent-harness space — Goose, Aider, Letta, and LangGraph among others — whose mechanisms it studied, adopted, and credits.
