#!/usr/bin/env python3
"""
push_gate.py — the D30 backstop: re-check every outgoing commit at the push boundary.

WHY A SECOND BOUNDARY (D30, the owner's call 2026-07-27, option B of the B-1 design question)
    Git runs `commit-msg` for `git commit` ONLY. Cherry-pick, revert, rebase and `git am` create
    commits without ever invoking it, and a commit that replaces the shim in scripts/git-hooks/
    disarms it for that very commit (git runs hooks from the worktree — commit_gate_test 17b).
    No commit-side fix changes any of that: they are git facts. But every commit that LEAVES the
    machine passes through `git push`, so pre-push is the one place a re-scan closes all of those
    at once. This module re-applies the SAME rules commit_gate applies — risk patterns, the
    [gate-ok:] override, anti-rubber-stamp record binding — to each outgoing commit individually.

WHAT IS DELIBERATELY DIFFERENT FROM commit_gate
    * FRESHNESS IS MEASURED AGAINST EACH COMMIT'S OWN DATE (the `asof` parameter of
      _one_record_problems), never against today. A record that was fresh when its commit was
      made must not go stale in the gap between commit and push, or pushing week-old, properly
      gated history would false-block. The push boundary re-checks that gating HAPPENED; it does
      not demand the evidence be young twice.
    * MERGE COMMITS ARE SKIPPED, same reason as at the commit boundary: a merge's diff is the
      union of its branch and its constituents are checked individually — they are in the range.
    * A RECORD MAY ARRIVE IN A LATER COMMIT of the same push. A cherry-picked risk commit cannot
      contain a record (it was made elsewhere); requiring same-commit evidence would make such
      history unpushable. So each risk commit may be vouched for by a binding record present
      anywhere in the OUTGOING RANGE AT OR AFTER that commit — you can repair history by adding
      evidence on top, which is also the only repair that needs no history rewrite.

THREAT MODEL, STATED HONESTLY
    `git push --no-verify` skips this hook too — the same explicit, typed act that skips the
    commit gate, and the same answer: against a seat determined to evade its own gates, no hook
    holds. This closes the SILENT paths (commits created without the gate ever being asked), not
    deliberate evasion. Commits never pushed are never re-checked; they also never leave the
    machine. Keep in sync with the THREAT MODEL block in commit_gate.py and the Honest-limits
    list in README.md.

USAGE
    push_gate.py <range_from> <range_to>     (called per-ref by scripts/git-hooks/pre-push)
    Exit 0 = allow the push · 1 = refuse it.
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from commit_gate import _message_override  # noqa: E402
from verification_gate import (  # noqa: E402
    V_BLOCKED, V_ERROR, V_FAIL_OPEN, V_PASS,
    _DEFAULT_PATTERNS, _load_config, _log, _one_record_problems, _risk_files, _risk_matches,
)

DEFAULT_MAX_AGE_DAYS = 14


def _git(root: Path, *args: str) -> str:
    try:
        r = subprocess.run(["git", "-C", str(root), *args],
                           text=True, capture_output=True, check=False)
        return r.stdout if r.returncode == 0 else ""
    except Exception:
        return ""


def _repo_root() -> Path | None:
    out = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                         text=True, capture_output=True, check=False)
    return Path(out.stdout.strip()) if out.returncode == 0 and out.stdout.strip() else None


def _outgoing(root: Path, rng_from: str, rng_to: str) -> list[str]:
    """Outgoing commit shas, oldest first, merges excluded (their constituents are in the range)."""
    out = _git(root, "rev-list", "--reverse", "--no-merges", f"{rng_from}..{rng_to}")
    return [ln.strip() for ln in out.splitlines() if ln.strip()]


def _commit_files(root: Path, sha: str) -> set[str]:
    """Paths this commit touches, deletions included — same posture as the commit gate (D30/#1)."""
    out = _git(root, "diff-tree", "--no-commit-id", "--name-only", "-r", sha)
    return {ln.strip() for ln in out.splitlines() if ln.strip()}


def _commit_date(root: Path, sha: str) -> date:
    raw = _git(root, "show", "-s", "--format=%cs", sha).strip()
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return date.today()  # unparseable date: fall back to the stricter measure


def _range_records(root: Path, shas: list[str], vdir: str) -> list[tuple[int, dict]]:
    """(position-in-range, record) for every verification record any outgoing commit adds/updates.

    Read from each COMMIT's tree (`git show <sha>:<path>`), never the worktree — the push-time
    twin of the index/worktree rule: the bytes that vouch must be bytes that are actually leaving.
    """
    vdir = vdir.rstrip("/") + "/"
    found: list[tuple[int, dict]] = []
    for i, sha in enumerate(shas):
        for f in _commit_files(root, sha):
            if not (f.startswith(vdir) and f.endswith(".json")):
                continue
            blob = _git(root, "show", f"{sha}:{f}")
            if not blob:
                continue  # the record was deleted in this commit — nothing to read
            try:
                rec = json.loads(blob)
            except Exception:
                continue
            if isinstance(rec, dict):
                found.append((i, rec))
    return found


def evaluate_range(root: Path, cfg: dict, rng_from: str, rng_to: str) -> tuple[bool, str]:
    """(allowed, reason) for one outgoing range. Pure so the tests can drive it directly."""
    shas = _outgoing(root, rng_from, rng_to)
    if not shas:
        return True, "nothing outgoing"

    patterns = cfg.get("risk_patterns") or _DEFAULT_PATTERNS
    tag_re = cfg.get("override_tag_regex") or r"\[gate-ok:[^\]]+\]"
    vdir = cfg.get("verification_dir") or "docs/status/verification"
    max_age = int(cfg.get("record_max_age_days") or DEFAULT_MAX_AGE_DAYS)
    records = _range_records(root, shas, vdir)

    failures: list[str] = []
    for i, sha in enumerate(shas):
        files = _commit_files(root, sha)
        matched = _risk_matches(files, patterns)
        if not matched:
            continue
        message = _git(root, "show", "-s", "--format=%B", sha)
        # The override travels in the message, so it survives rebase/cherry-pick — which is what
        # makes "a rebase of properly-gated history still pushes" true (accepted-cost boundary).
        if _message_override(message, tag_re):
            continue
        risky = _risk_files(files, patterns)
        asof = _commit_date(root, sha)
        # Vouching records: any binding record present in the range at or after this commit.
        if any(pos >= i and not _one_record_problems(rec, risky, max_age, asof=asof)
               for pos, rec in records):
            continue
        failures.append(f"{sha[:10]} ({', '.join(sorted(risky)[:3])}"
                        f"{'…' if len(risky) > 3 else ''})")

    if not failures:
        return True, f"outgoing range clean ({len(shas)} commit(s))"
    return False, ("unvouched risk commit(s) in the outgoing range — made past the commit gate "
                   "(cherry-pick/rebase/am/shim edit?): " + "; ".join(failures))


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: push_gate.py <range_from> <range_to>", file=sys.stderr)
        return 2
    root = _repo_root()
    if root is None:
        return 0
    cfg = _load_config(root)
    if not cfg or not cfg.get("enabled"):
        return 0  # per-project opt-in — an unconfigured repo pushes untouched (ADR 0010)

    try:
        allowed, reason = evaluate_range(root, cfg, sys.argv[1], sys.argv[2])
    except Exception as exc:
        if cfg.get("fail_closed", True):
            print(f"\n  ⛔ push gate errored and fail_closed is set: {exc}\n", file=sys.stderr)
            _log(root, V_ERROR, f"push gate error: {exc}", gate="push")
            return 1
        _log(root, V_FAIL_OPEN, f"push gate crashed, fail_open — range UNEXAMINED: {exc}", gate="push")
        return 0

    if allowed:
        _log(root, V_PASS, f"push: {reason}", gate="push")
        return 0
    _log(root, V_BLOCKED, f"push: {reason}", gate="push")
    print(f"\n  ⛔ PUSH REFUSED — {reason}\n", file=sys.stderr)
    print("  These commits touch risk triggers but were never vouched for — they were created on\n"
          "  a path that skips the commit gate (cherry-pick, revert, rebase, `git am`, or a shim\n"
          "  edit). Add a verification record for them in a NEW commit on top (no history rewrite\n"
          "  needed) or, if you have verified by other means, amend/reword with [gate-ok: reason].\n",
          file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
