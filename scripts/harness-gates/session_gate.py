#!/usr/bin/env python3
"""session_gate.py — surface memory + prove the enforcer is alive, automatically, every session.

WHAT
  A SessionStart hook that prints short blocks to stdout (which Claude Code injects into the
  session as context):
    1. RECALL INDEX — a tiny pointer to the known problem-pattern dossiers, so "we solved this class
       before" is in front of the seat at every session start with nothing to remember. *Inject small,
       pull big*: only pointers here; the full dossier is read on demand when it matches (the memory & recall design).
    2. STRATEGY REPERTOIRE — the twin of block 1, one layer up (the strategy-repertoire design): a tiny `name — trigger`
       index of the known *methods* (docs/strategies/), built live from the card frontmatter, so the
       seat can pick the best-fit strategy at intake instead of re-deriving it. Full card pulled on
       demand. Silent if the project has not adopted the repertoire.
    3. WATCHDOGS — reads the verification gate's append-only log and reports whether it is configured
       and firing; and reports whether the strategy repertoire is going stale while work happens. If a
       gate is missing, disabled, or has errored, it says so LOUDLY. This is "who watches the watchman"
      : the enforcer's (and the repertoire's) ABSENCE is made mechanically visible,
       the same move as the invocation log one level up.

WHY
  Storing a dossier is necessary but not sufficient — a recall that must be *remembered* is moot
 . SessionStart is the robust, always-on channel (the same one that delivers the
  inter-session mailbox): it needs no trigger and cannot be skipped, so it is the reliable half of
  automatic recall. See docs/design/memory-and-recall.md.

INERT BY DEFAULT
  If .claude/harness-gates.json is absent or {"enabled": false} this prints nothing and exits 0, so
  the same hook can live at user scope yet stay silent in projects that did not opt in.

GOTCHAS
  * Output is kept SMALL on purpose — an always-injected block is standing context cost (context rot;
    Claude Code docs: shorter is better). Pointers, not content.
  * Must never fail the session: any error => print nothing, exit 0.
  * stdlib only, portable.
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

CONFIG_REL = ".claude/harness-gates.json"
LOG_REL = "docs/status/verification-gate.log"
INDEX_REL = "docs/status/known-patterns.md"
STRATEGIES_REL = "docs/strategies"  # the strategy repertoire (the strategy-repertoire design) — one card per *.md


def _repo_root() -> Path | None:
    try:
        out = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, timeout=5)
        if out.returncode == 0 and out.stdout.strip():
            return Path(out.stdout.strip())
    except Exception:
        pass
    return None


def _gate_health(root: Path) -> str:
    """One line on whether the enforcer is alive, from its own log (make absence visible)."""
    log = root / LOG_REL
    if not log.exists():
        return ("⚠️  verification gate: NO LOG — it has never fired. If risk-triggering commits have "
                "happened, the gate is not running. Check .claude/settings.json / run /hooks.")
    try:
        lines = [ln for ln in log.read_text().splitlines() if ln.strip()]
        if not lines:
            return "⚠️  verification gate: log present but empty — not yet exercised."
        last = lines[-1].split("\t")
        stamp = last[0] if last else "?"
        errs = sum(1 for ln in lines if "\tERROR\t" in ln)
        blocks = sum(1 for ln in lines if "\tBLOCKED\t" in ln)
        overrides = sum(1 for ln in lines if "\toverride\t" in ln)
        # Override/record are self-satisfiable escape hatches (by design); surfacing their COUNT is
        # what makes that tolerable — "who watches the watchman" only works if abuse is visible.
        flags = []
        if errs:
            flags.append(f"errors: {errs}")
        if overrides:
            flags.append(f"overrides: {overrides}")
        note = f"  ({', '.join(flags)})" if flags else ""
        warn = "  ⚠️ review override usage" if overrides and overrides * 2 >= len(lines) else ""
        return (f"✅ verification gate: alive — {len(lines)} checks, {blocks} blocked, "
                f"last {stamp}{note}.{warn}")
    except Exception:
        return "⚠️  verification gate: log unreadable."


def _frontmatter(text: str) -> dict[str, str]:
    """Parse the tiny leading `--- ... ---` YAML-ish header. stdlib only, forgiving."""
    if not text.startswith("---"):
        return {}
    fm: dict[str, str] = {}
    for ln in text.split("\n", 1)[-1].splitlines():
        if ln.strip() == "---":
            break
        if ":" in ln:
            k, _, v = ln.partition(":")
            fm[k.strip()] = v.strip()
    return fm


def _strategy_index(root: Path) -> str:
    """Build the tiny always-on strategy index from the card frontmatter (the strategy-repertoire design).

    *Inject small, pull big*: only `name — trigger` per card, so the repertoire is faintly present
    every session (the model-native latticework) and the full card is read on demand when a trigger
    matches. Fresh every session — no separate index file to keep in sync. Silent if the folder is
    absent (a project that has not adopted the repertoire).
    """
    d = root / STRATEGIES_REL
    if not d.is_dir():
        return ""
    rows: list[str] = []
    for f in sorted(d.glob("*.md")):
        if f.name.lower() == "readme.md":
            continue
        try:
            fm = _frontmatter(f.read_text())
        except Exception:
            continue
        name = fm.get("name") or f.stem
        trig = fm.get("trigger", "").strip()
        if trig:
            rows.append(f"  • {name} — {trig}")
    if not rows:
        return ""
    head = ("=== Strategy repertoire — pick the best-fit BEFORE solving; don't re-derive the method "
            "(the strategy-repertoire design) ===\n"
            "At intake, name the candidate strategies + choose one with a reason. Pull the full card "
            "on match:\n"
            "  Read docs/strategies/<name>.md   ·   python3 learning-system/rag.py query \"<problem>\"")
    tail = "After solving a non-trivial problem, bank the method:  /capture-strategy"
    return "\n".join([head, *rows, tail])


def _capture_health(root: Path) -> str:
    """Soft watchdog: make a STALE repertoire mechanically visible — a log, not a nag (the strategy-repertoire design).

    We can't reliably count 'problems solved', so we use an honest proxy: the repertoire size and how
    many commits have landed since a strategy card was last touched. If work is happening but nothing
    is being captured, it says so gently. No blocking — capture is soft-first by design.
    """
    d = root / STRATEGIES_REL
    if not d.is_dir():
        return ""
    cards = [f for f in d.glob("*.md") if f.name.lower() != "readme.md"]
    n = len(cards)
    try:
        last = subprocess.run(["git", "log", "-1", "--format=%cs", "--", STRATEGIES_REL],
                              cwd=root, capture_output=True, text=True, timeout=5).stdout.strip()
        since = subprocess.run(["git", "rev-list", "--count", "--since=10.days", "HEAD"],
                               cwd=root, capture_output=True, text=True, timeout=5).stdout.strip()
        gap = subprocess.run(["git", "rev-list", "--count", f"{last}..HEAD"] if last else ["true"],
                             cwd=root, capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        return f"🧠 strategy repertoire: {n} cards."
    if last and gap.isdigit() and int(gap) >= 8:
        return (f"🧠 strategy repertoire: {n} cards; last captured {last}, {gap} commits since — "
                f"solved something worth a card? run /capture-strategy.")
    tail = f"; last captured {last}" if last else ""
    return f"🧠 strategy repertoire: {n} cards{tail}."


def main() -> None:
    root = _repo_root()
    if root is None:
        sys.exit(0)
    try:
        cfg = json.loads((root / CONFIG_REL).read_text())
    except Exception:
        cfg = None
    if not isinstance(cfg, dict) or not cfg.get("enabled"):
        sys.exit(0)  # not opted in -> silent

    out: list[str] = []
    # 1. Recall index — known PROBLEM-patterns (tiny; pull-on-demand)
    idx = root / INDEX_REL
    if idx.exists():
        try:
            out.append(idx.read_text().rstrip())
        except Exception:
            pass
    # 2. Strategy repertoire — known METHODS (the strategy-repertoire design; tiny; pull-on-demand)
    strat = _strategy_index(root)
    if strat:
        out.append("")
        out.append(strat)
    # 3. Watchdogs — make the enforcer's + the repertoire's health/absence visible
    out.append("")
    out.append(_gate_health(root))
    cap = _capture_health(root)
    if cap:
        out.append(cap)

    if out:
        print("\n".join(out))
    sys.exit(0)


if __name__ == "__main__":
    main()
