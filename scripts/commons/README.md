# Knowledge Commons (MCP) — Phase 4, v1

The second half of the product promise: **one message bus** (Phase 2/3, `scripts/bus/`) and
**one shared knowledge commons** — this. Dated, re-verified knowledge that any seat can recall,
so no seat re-derives what another already learned.

> **Authority:** the two-tier rule (no model may promote its own writes) · the security gate covers the write
> path and the launch-arg permission model, not query) · D3 (human-readable, git-versioned
> markdown) · D10 (containment is architectural). Design: the origin project's Phase-4 commons design note.

## What was actually built

The vault, the multi-root collision-safe index and the embed/query loop already existed
(`learning-system/`, the maintainer's 2026-07-19 design). Phase 4 added the three things that were missing:

| | |
|---|---|
| **An MCP surface** | `rag.py` was reachable only by a seat that could run `python3`. The local-model seats the commons exists to serve **have no shell** — so the commons was not shared infrastructure, it was a private script next to a shared folder. |
| **A write boundary** | Write capability comes from the **launch configuration the maintainer controls**, never from anything a model says. A permission scope, not a prompt. |
| **A freshness model** | Every entry carries `verified` + `window`; query returns `stale: true` past the window rather than hiding it. This is what turns "dated and re-verified" from a sentence into behaviour. |

## The two tiers

```
<vault>/Curated-Examples/   canonical — trusted, cross-project. Entries arrive ONLY by promotion.
<vault>/Quarantine/         everything a seat writes over MCP. Indexed, but fenced as untrusted.
```

**Promotion is a gate, not a tool.** No MCP tool moves a file between them; `core.py` has no
`promote()` and `test_core.py` asserts that absence. the maintainer (or a gate command) moves the file.

*Why so strict:* the commons is **cross-project** — every sibling project indexes the same
vault-top `Curated-Examples/`. A poisoned canonical entry would be recalled by seats in every
project, so a model-drivable promotion path would turn one prompt injection into fleet-wide
knowledge corruption.

> The design proposal sketched a third write scope, `canonical`. **Not implemented** — D13 (the
> recorded decision) says everything a seat writes over MCP lands in Quarantine, and a canonical
> write tool would reopen promotion by laundering (read a poisoned quarantine entry, write its
> content back as a fresh canonical one). Scopes are `none` and `quarantine`.

## Registering a seat

```bash
# read-only — the default, and what every unharnessed local model gets
claude mcp add commons -- "<repo>/.venv/bin/python" "<repo>/scripts/commons/server.py" \
    --seat <id>

# may deposit notes into Quarantine
claude mcp add commons -- "<repo>/.venv/bin/python" "<repo>/scripts/commons/server.py" \
    --seat <id> --write quarantine
```

`--seat` and `--write` are **launch arguments, not tool parameters** — that is the whole security
model. A seat cannot widen its own scope or write as another seat, because neither value is
reachable from inside a tool call. An unknown scope fails closed.

## Tools

| Tool | Scope | Notes |
|---|---|---|
| `commons_query(question, k, include_stale)` | any | returns `tier`, `verified`, `window`, `stale`; quarantine hits come back fenced |
| `commons_sources()` | any | which shelves are indexed, note counts, this seat's own write scope |
| `commons_write(title, body, verified, window, source, supersedes)` | `quarantine` | always lands in Quarantine; secret-scrubbed before touching disk |
| `commons_reindex(rebuild)` | `quarantine` | incremental; call after a write |

## Layout

| File | |
|---|---|
| `core.py` | all behaviour. **Zero `mcp` imports** — the same split as the bus, so the imminent MCP 2026-07-28 / SDK v2 break is a rewrite of one file. |
| `server.py` | thin FastMCP transport wrapper. If you write an `if` about entries here, it belongs in `core.py`. |
| `test_core.py` | 34 checks, real files in a temp vault. Run: `python3 scripts/commons/test_core.py` |
| `verify_commons_mcp.py` | the acceptance gate — two real server subprocesses over stdio. Run: `./.venv/bin/python scripts/commons/verify_commons_mcp.py` |

## Gotchas

- **Secret scrubbing is mechanical, not policy.** Local models write here and run *outside* the
  harness — they never read the no-secrets rule, so `core._scrub` enforces it at write time,
  reusing the bus's scrubber (one scrubber, two callers). It **fails closed**: if the scrubber
  cannot be loaded, the write is refused rather than written unscrubbed.
- **The fence is nonce-marked**, adopted from `harness-gates/session_gate.py`. A fixed banner is
  decorative — content that knows the marker can close the fence early and land its payload
  outside it. `bus/core.fence()` adopted this on 2026-07-26 (D29 — a cross-repo channel cannot
  ship a closable fence); the three copies are held together by the `untrusted-content-fence`
  entry in `docs/harness/rule-owners.json`, so `check-harness.py` FAILS if they drift apart.
- **Adding a RAG source root?** `LEARNING_RAG_SOURCES` in `.claude/settings.json` *replaces* the
  default list, so a root added only in `config.py` is silently dropped. That already cost us
  `docs/strategies/` (the strategy repertoire was never indexed while its design note said it was). The
  quarantine shelf is therefore appended **unconditionally** in `config._with_quarantine()`.
- **A missing shelf is skipped, not an error** — the quarantine directory is created by
  `ensure_layout()` on first server start.
