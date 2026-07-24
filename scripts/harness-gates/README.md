# harness-gates — the unskippable hooks

Three small, stdlib-only, portable Python hooks that run *outside* the model. Inert by default: nothing
fires in a project that hasn't opted in.

| File | Hook | What it does |
|---|---|---|
| `verification_gate.py` | `PreToolUse` (Bash) | Intercepts `git commit`. If the change touches a **risk-trigger** (secrets, auth, access-control, schema/migrations, dependencies, deploy, the harness itself) it **blocks** the commit unless a verification record is part of the same commit, or the message carries an override tag. Non-risk commits pass silently. |
| `session_gate.py` | `SessionStart` | Injects a tiny **recall index** (known problem-patterns) + the **strategy repertoire** index, and runs **watchdogs** that surface whether the gate is alive and whether the repertoire is going stale. |
| `gate_test.py` | — | Proves the gate against a **real throwaway git repo** (not mocks): builds a repo, stages real files, feeds the exact hook payload, asserts on the process exit code. Run: `python3 scripts/harness-gates/gate_test.py`. |

## Enable it

Drop `.claude/harness-gates.json` at the repo root:

```json
{ "enabled": true, "verification_dir": "docs/status/verification" }
```

Register the hooks in your Claude Code settings (see `.claude/settings.example.json`). Absent or
`{"enabled": false}` config → the hooks are a silent no-op, so the same hook can live at user scope yet
enforce only where opted in.

## Design

- **Fail open, loud.** A *process* gate is a seatbelt, not a containment wall — if the script errors it
  WARNS and ALLOWS (a watchdog surfaces it), rather than locking you out of committing. Set
  `"fail_closed": true` to block-on-error instead.
- **Commit detection is hardened** against alias / quote-split / simple-variable evasion; the honest
  residual (constructs only a shell can evaluate) is documented in the code.

## Honest limits

- v1 accepts the *presence* of a well-formed verification record; binding the record to the specific
  diff (anti-rubber-stamp) is future work, stated not hidden.
- The hooks use Claude Code's hook system. The idea is portable; this wiring is not yet.

Background: [`../../docs/design/enforcement-not-prose.md`](../../docs/design/enforcement-not-prose.md) ·
[`../../docs/design/memory-and-recall.md`](../../docs/design/memory-and-recall.md).
