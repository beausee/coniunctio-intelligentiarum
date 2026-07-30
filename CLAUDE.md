# CLAUDE.md — Coniunctio Intelligentiarum (harness template)

This project uses the **Coniunctio** harness. [`AGENTS.md`](AGENTS.md) is the runtime-neutral operating
contract; this file is the Claude Code adapter that defers to it. Replace the placeholders below for
your project.

- **Project:** `<name>` — `<one-line purpose>`
- **Stack:** `<stack>`

## How to work
1. For non-trivial tasks: a short plan first; search the repo for existing patterns before inventing.
2. Make the smallest coherent change that satisfies the task.
3. Run the relevant validation before reporting success; **never claim tests passed unless they ran.**
4. Honor the gates below.
5. Document as you code — file headers, the public surface, the *why* and the gotchas.

## Strategy select (at intake)
Consult the strategy index injected at session start (cards in [`docs/strategies/`](docs/strategies/)).
Name the candidate strategies, the problem-signature, and pick the best-fit **with a reason** — don't
re-derive the method. After solving a non-trivial problem, **bank the method** as a new card in
`docs/strategies/` (copy an existing card's frontmatter shape) so the next session inherits it.

## Gates
- **Verification gate** — a risk-triggering commit requires an evidence record **bound to the diff**;
  enforced by a git `commit-msg` hook (`scripts/harness-gates/commit_gate.py`, wired via
  `core.hooksPath` → `scripts/git-hooks/`). Record shape: `docs/status/verification/example.json`.
- **Security gate** — required on any **risk trigger**: auth, secrets/env, access-control,
  schema/migrations, dependencies, deploy, or anything touching sensitive data.
- **Human gate** — the human owns merge, deploy, production changes, and anything irreversible.

## Working autonomy
Reversible work (edits, reads, searches, local commands) runs — it's protected by git history, not by
prompts. Escalate (stop and ask) only for a destructive/irreversible action, a risk trigger, or an
unresolved decision.

## Safety
No secrets in source, prompts, or logs. State the risk before touching auth, schema, or security
boundaries. A control that must be invited is not a boundary — prefer a mechanism.
