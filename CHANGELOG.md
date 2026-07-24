# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/), and the project aims to follow semantic versioning.

## [0.1.0] — Unreleased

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
