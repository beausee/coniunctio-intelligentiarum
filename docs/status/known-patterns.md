# Known patterns — the always-on recall index

**What this file is.** The `SessionStart` hook (`scripts/harness-gates/session_gate.py`) injects this
file verbatim at the start of every session. It is the *small* half of **inject small, pull big**: a
few lines that stay present in context all the time, each pointing at the full dossier to read when it
matters. A recall that must be *remembered* is moot — this one arrives without being asked for.

**How to use it.** Add one line per hard-won pattern: the shape of the problem, then where the detail
lives. Keep each entry to a single line — this competes for context with real work, and an index that
grows into a document stops being an index. Prune anything that stops earning its line.

**Format** — `- **<pattern name>** — <one-line signature>. → <where the detail lives>`

## Patterns

- **Tests pass, tool is weak** — a tool scores well on a corpus it invented and badly on reality; the
  suite encodes the design's assumptions rather than the world's behavior.
  → `docs/design/why-tests-pass-but-tools-are-weak.md`
- **A control that must be invited** — a rule lives in prose, so firing it is the agent's own
  decision, and adherence decays silently deep in a session. → `docs/design/enforcement-not-prose.md`
- **Fixing a parser bypass creates the next one** — each round's fix rescopes one scan and leaves
  others open; the target itself is unwinnable, so delete the class instead of patching it.
  → `docs/design/enforcement-not-prose.md`

*(Replace these seeds with your project's own as you accumulate them — they are examples of the shape,
not a canon. This file is yours; the harness only injects it.)*
