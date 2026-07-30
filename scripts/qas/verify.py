#!/usr/bin/env python3
"""verify.py — the mechanical half of the Definition of Done (ADR 0009 Phase 1, D23).

WHAT
  Walks the Definition of Done's nine items (your project's done-bar; see AGENTS.md) and answers each one MECHANICALLY where
  a machine can, and HONESTLY (`NEEDS-OWNER`) where only the owner's judgment can. One run, one verdict:

    exit 0  PASS        every mechanical check green, nothing left for the owner
    exit 2  NEEDS-OWNER  every mechanical check green, but judgment items remain — a VALID loop
                        exit: the caller files the item to the owner's surface and pivots (discipline #4)
    exit 1  FAIL        at least one mechanical check failed — "done" may not be claimed

  This is the termination predicate the loop layer (ADR 0009) builds on: `/goal` conditions and the
  future agent-hook verifier (Phase 6) ask "does verify.py exit 0/2?" — a command exit code, not
  prose a transcript-only evaluator can be talked into.

WHY (the self-oracle line, stated honestly)
  The seat that did the work also runs this script, so this is NOT independent verification — it is
  the mechanical floor under it (docs/design/why-tests-pass-but-tools-are-weak.md). What it guarantees: the
  listed commands truly ran and truly exited 0 IN THIS PROCESS. What it cannot guarantee: that the
  suites themselves are strong. Independence arrives in Phase 6 (an agent-hook verifier re-running
  this script itself); until then the QAS agent stays in the loop for judgment items.

THE NINE ITEMS → CHECK IDS (keep in sync with your project's definition of done)
  D1 acceptance evidence   → mechanical HALF: a verification record (docs/status/verification/)
                             dated within record_max_age_days that names ≥1 changed risk file when
                             the change is risk-triggering; the "criteria truly met" half is the owner's
                             → NEEDS-OWNER whenever the record half passes only formally.
  D2 validation ran        → RUN the configured suites (config `validation`), never trust a claim.
  D3 security gate         → risk-trigger detection over the change set (patterns REUSED from
                             harness-gates/verification_gate.py — one canonical list, no drift);
                             risk-triggered + no record ⇒ FAIL, with record ⇒ PASS-proxy.
  D4 no secrets            → conservative content scan of the CHANGE SET only (added lines).
  D5 UI                    → config `not_applicable` (this project: infrastructure, no client app).
  D6 AI golden + cost      → runs config `golden_command` when the change touches config `ai_paths`;
                             null command + touched paths ⇒ NEEDS-OWNER, untouched ⇒ SKIP.
  D7 documented            → mechanical PROXY: changed/new .py files carry a module docstring;
                             depth of documentation stays a judgment call (noted, not faked).
  D8 00-MASTER updated     → PROXY: a change set above `significant_files` files that touches no
                             docs/planning|docs/status path ⇒ NEEDS-OWNER (the log may be owed).
  D9 no ⛔ STOP assumed     → scan the change set's ADDED lines for the ⛔ marker ⇒ NEEDS-OWNER
                             (a STOP inside the diff means an unresolved point may be being built past).

SCOPE OF "THE CHANGE"
  Default: the working tree vs HEAD (staged ∪ unstaged ∪ untracked) — what a "done" claim is about
  mid-session. `--range A..B` verifies committed history instead (loop iterations verify their own
  commit). Suites (D2/D6) always run against the CURRENT tree regardless of scope.

CONFIG — .claude/qas-verify.json (project VALUES per the harness-ownership design note; this file is mechanism)
  { "validation": [ {"name": ..., "cmd": [...], "timeout": s}, ... ],
    "golden_command": [...] | null,   "ai_paths": [regex, ...],
    "not_applicable": ["ui"],         "record_max_age_days": 3,
    "significant_files": 6,           "risk_patterns": [...]  # optional override }
  Absent config ⇒ FAIL D2 loudly (a verifier with nothing to verify is the silent-capture shape,
  2026-07-21 class — it must never look green because it was never wired).

OUTPUT
  Human table to stdout; `--json` adds a machine report (for /goal, traces, the Phase-6 hook).
  Never prints file contents or matched secret VALUES — names, counts and pattern names only
  (same redaction posture as the other gates).

GOTCHAS
  * Risk patterns are IMPORTED from verification_gate._DEFAULT_PATTERNS — edit THERE, never here
    (rule-owners: one address per rule; a second copy is the drift the 2026-07-25 audit found).
  * stdlib only, portable python3 — house style of scripts/harness-gates/ and scripts/prompt-guard/.
  * Mutation-tested by scripts/qas/verify_test.py: every check is PROVEN able to fail. A check
    that cannot fail reports safety it does not provide.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

# One canonical risk-pattern list (see GOTCHAS above).
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "harness-gates"))
from verification_gate import _DEFAULT_PATTERNS  # noqa: E402

CONFIG_REL = ".claude/qas-verify.json"
RECORDS_REL = "docs/status/verification"

PASS, FAIL, NEEDS_OWNER, SKIP = "PASS", "FAIL", "NEEDS-OWNER", "SKIP"

# Conservative added-line secret shapes (D4). Values are never echoed back.
_SECRET_PATTERNS = [
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("slack-token", re.compile(r"\bxox[abpors]-[0-9A-Za-z-]{10,}\b")),
    ("github-token", re.compile(r"\bgh[pousr]_[0-9A-Za-z]{36,}\b")),
    ("generic-assignment", re.compile(
        r"(?i)\b(api[_-]?key|secret|passwd|password|token)\b\s*[:=]\s*['\"][^'\"\s]{12,}['\"]")),
]


def _run(cmd: list[str], cwd: Path, timeout: int = 30) -> tuple[int, str]:
    """Run a command; (returncode, combined output). Never raises — a broken command is a finding.
    AOL_TRACE=0: suites exercise fixtures, and fixture events must never enter the real trace
    corpus (scripts/trace/trace.py kill-switch) — the corpus is for real work only."""
    try:
        import os
        p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, "AOL_TRACE": "0"})
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, f"TIMEOUT after {timeout}s"
    except Exception as e:  # missing binary, etc.
        return 127, f"could not run: {e}"


def _repo_root() -> Path:
    rc, out = _run(["git", "rev-parse", "--show-toplevel"], Path.cwd())
    if rc != 0:
        print("verify.py: not inside a git repository", file=sys.stderr)
        sys.exit(1)
    return Path(out.strip())


def _change_set(root: Path, rng: str | None) -> list[str]:
    """Repo-relative changed paths: working tree vs HEAD by default, or a committed --range."""
    if rng:
        rc, out = _run(["git", "diff", "--name-only", rng], root)
        return sorted(p for p in out.splitlines() if p.strip()) if rc == 0 else []
    files: set[str] = set()
    for args in (["git", "diff", "--name-only", "HEAD"],
                 ["git", "ls-files", "--others", "--exclude-standard"]):
        rc, out = _run(args, root)
        if rc == 0:
            files.update(p for p in out.splitlines() if p.strip())
    return sorted(files)


def _added_lines(root: Path, rng: str | None, path: str) -> list[str]:
    """ADDED lines of one changed file (new side only) — what D4/D9 scan. Untracked ⇒ whole file."""
    rc, out = _run(["git", "diff", "-U0", rng if rng else "HEAD", "--", path], root)
    if rc == 0 and out.strip():
        return [l[1:] for l in out.splitlines() if l.startswith("+") and not l.startswith("+++")]
    try:  # untracked file: every line is an added line
        return (root / path).read_text(errors="replace").splitlines()
    except Exception:
        return []


def _risk_files(files: list[str], patterns: list[str]) -> list[str]:
    out = []
    for f in files:
        for pat in patterns:
            try:
                if re.search(pat, f):
                    out.append(f)
                    break
            except re.error:
                continue
    return out


def _fresh_record(root: Path, risk_files: list[str], max_age_days: int) -> tuple[str | None, str]:
    """A fresh verification record that BINDS to this change; (None, why) if there is none.

    Binding rule: the record must NAME a changed risk file (basename accepted) — the same
    anti-rubber-stamp check the commit gate applies, so evidence has to be about THIS work.

    WHY THIS SEARCHES INSTEAD OF PICKING (fixed 2026-07-26). It used to take the newest record by
    date, break ties by filename, and then demand that whichever one it landed on named a changed
    risk file. That failed in both directions on the same day it was noticed:
      * false FAIL — a record written for this very change was ignored because a same-date
        neighbour sorted later alphabetically;
      * false PASS — that neighbour could satisfy the check by merely mentioning one of the
        filenames, so last week's record for auth.py would vouch for today's rewrite of it. A
        verifier that accepts unrelated evidence is the rubber stamp the binding rule exists to
        refuse, one layer up from the commit gate.
    Freshness and binding are BOTH required, so the search is over fresh records for a binding one;
    newest first, filename as a deterministic tie-break so the answer never depends on readdir order.
    """
    rec_dir = root / RECORDS_REL
    if not rec_dir.is_dir():
        return None, "no records directory"
    fresh: list[tuple[str, str, dict]] = []
    for p in sorted(rec_dir.glob("*.json")):
        try:
            rec = json.loads(p.read_text())
            d = datetime.strptime(str(rec.get("date", "")), "%Y-%m-%d").date()
        except Exception:
            continue
        if date.today() - d <= timedelta(days=max_age_days):
            fresh.append((str(rec.get("date")), p.name, rec))
    if not fresh:
        return None, f"no record dated within {max_age_days} days"
    fresh.sort(key=lambda t: (t[0], t[1]), reverse=True)   # newest first, deterministic ties
    if not risk_files:
        return fresh[0][1], "ok"
    # Prefer the record that COVERS THE MOST of this change. Any binding record is legal, but
    # "names at least one" is a weak bind: on the first real run of the fixed search, a neighbouring
    # record that happened to mention one changed file was returned ahead of the record written for
    # the change itself. Scoring by coverage picks the evidence that is actually about this work,
    # and keeps date/filename only as tie-breaks so the result stays deterministic.
    scored = []
    for d, name, rec in fresh:
        body = json.dumps(rec)
        named = sum(1 for f in risk_files if (f in body or Path(f).name in body))
        if named:
            scored.append((named, d, name))
    if not scored:
        return None, (f"no fresh record NAMES any of the {len(risk_files)} changed risk file(s) "
                      f"({len(fresh)} fresh record(s) checked)")
    scored.sort(reverse=True)
    named, _, name = scored[0]
    return name, f"ok ({named}/{len(risk_files)} risk file(s) named)"


def main() -> int:
    ap = argparse.ArgumentParser(description="Mechanical Definition-of-Done verifier (ADR 0009 Phase 1)")
    ap.add_argument("--range", dest="rng", default=None, help="verify a committed range A..B instead of the working tree")
    ap.add_argument("--json", action="store_true", help="append a machine-readable JSON report")
    ap.add_argument("--skip-validation", action="store_true", help="skip D2/D6 suite runs (fast structural pass; D2 reports SKIP)")
    args = ap.parse_args()

    root = _repo_root()
    cfg_path = root / CONFIG_REL
    results: dict[str, tuple[str, str]] = {}  # id -> (verdict, evidence)

    try:
        cfg = json.loads(cfg_path.read_text())
    except Exception as e:
        # A verifier with no config must FAIL loudly, never look green (silent-capture class).
        print(f"FAIL — {CONFIG_REL} missing/unreadable ({e}); the verifier is not wired", file=sys.stderr)
        return 1

    files = _change_set(root, args.rng)
    patterns = cfg.get("risk_patterns") or _DEFAULT_PATTERNS
    risky = _risk_files(files, patterns)
    na = set(cfg.get("not_applicable", []))

    # D2 — validation actually run (run first: everything else is moot when the build is red)
    if args.skip_validation:
        results["D2-validation"] = (SKIP, "--skip-validation (structural pass only)")
    else:
        suites = cfg.get("validation", [])
        if not suites:
            results["D2-validation"] = (FAIL, "config lists no validation commands")
        else:
            fails, ran = [], []
            for s in suites:
                rc, out = _run(s["cmd"], root, timeout=int(s.get("timeout", 120)))
                tail = out.strip().splitlines()[-1] if out.strip() else ""
                ran.append(f"{s['name']}: rc={rc}")
                if rc != 0:
                    fails.append(f"{s['name']} (rc={rc}: {tail[:120]})")
            results["D2-validation"] = (FAIL, "; ".join(fails)) if fails else (PASS, "; ".join(ran))

    # D1 — acceptance evidence (mechanical half) + D3 — security gate on risk triggers
    rec_name, rec_why = _fresh_record(root, risky, int(cfg.get("record_max_age_days", 3)))
    if risky:
        if rec_name:
            results["D1-acceptance-evidence"] = (
                NEEDS_OWNER, f"record {rec_name} binds the change; whether criteria are truly MET is the owner's half")
            results["D3-security-gate"] = (
                PASS, f"{len(risky)} risk file(s); record {rec_name} names the change (proxy — see self-oracle note)")
        else:
            results["D1-acceptance-evidence"] = (FAIL, rec_why)
            results["D3-security-gate"] = (FAIL, f"{len(risky)} risk file(s) and {rec_why}")
    else:
        results["D1-acceptance-evidence"] = (
            (NEEDS_OWNER, "no risk files; acceptance-met is a judgment call") if files
            else (SKIP, "empty change set"))
        results["D3-security-gate"] = (SKIP, "no risk-trigger files in the change set")

    # D4 — no secrets in the ADDED lines of the change set
    hits = []
    for f in files:
        for line in _added_lines(root, args.rng, f):
            for pname, rx in _SECRET_PATTERNS:
                if rx.search(line):
                    hits.append(f"{f}: {pname}")
                    break
    results["D4-no-secrets"] = (FAIL, "; ".join(sorted(set(hits)))) if hits else (PASS, f"{len(files)} changed file(s) scanned, added lines only")

    # D5 — UI (project value: not applicable here)
    results["D5-ui"] = (SKIP, "not_applicable per config") if "ui" in na else (NEEDS_OWNER, "UI checks are visual — the owner's eyes")

    # D6 — AI golden tests, only when the change touches the AI pipeline
    ai_hit = _risk_files(files, cfg.get("ai_paths", []))
    if not ai_hit:
        results["D6-ai-golden"] = (SKIP, "change touches no configured ai_paths")
    elif args.skip_validation:
        results["D6-ai-golden"] = (SKIP, "--skip-validation")
    elif cfg.get("golden_command"):
        rc, out = _run(cfg["golden_command"], root, timeout=300)
        results["D6-ai-golden"] = (PASS, "golden suite rc=0") if rc == 0 else (FAIL, f"golden suite rc={rc}")
    else:
        results["D6-ai-golden"] = (NEEDS_OWNER, f"AI paths touched ({len(ai_hit)}) but no golden_command configured")

    # D7 — documentation proxy: changed .py files carry a module docstring
    undoc = []
    for f in files:
        if f.endswith(".py") and (root / f).is_file():
            try:
                import ast
                if ast.get_docstring(ast.parse((root / f).read_text(errors="replace"))) is None:
                    undoc.append(f)
            except SyntaxError:
                undoc.append(f + " (unparseable)")
    results["D7-documented"] = (FAIL, "no module docstring: " + "; ".join(undoc)) if undoc else \
        (PASS, "all changed .py files carry module docstrings (depth stays a judgment call)")

    # D8 — decision-log currency proxy
    sig = int(cfg.get("significant_files", 6))
    touches_log = any(f.startswith(("docs/planning/", "docs/status/")) for f in files)
    if len(files) >= sig and not touches_log:
        results["D8-master-updated"] = (NEEDS_OWNER, f"{len(files)} files changed, no docs/planning|docs/status touch — is the log owed an entry?")
    else:
        results["D8-master-updated"] = (PASS, "change set small or log/status touched")

    # D9 — no ⛔ STOP built past: the marker inside ADDED lines means an unresolved point is in play
    stops = [f for f in files if any("⛔" in l for l in _added_lines(root, args.rng, f))]
    results["D9-no-stop-assumed"] = (NEEDS_OWNER, "⛔ marker in: " + "; ".join(stops)) if stops else \
        (PASS, "no ⛔ marker in the change set's added lines")

    # ---- verdict + report -----------------------------------------------------------------
    order = ["D1-acceptance-evidence", "D2-validation", "D3-security-gate", "D4-no-secrets",
             "D5-ui", "D6-ai-golden", "D7-documented", "D8-master-updated", "D9-no-stop-assumed"]
    width = max(len(k) for k in order)
    for k in order:
        v, why = results[k]
        print(f"  {k:<{width}}  {v:<10}  {why}")
    verdict = FAIL if any(v == FAIL for v, _ in results.values()) else \
        (NEEDS_OWNER if any(v == NEEDS_OWNER for v, _ in results.values()) else PASS)
    print(f"VERDICT: {verdict}  ({len(files)} changed file(s); scope: {args.rng or 'working tree vs HEAD'})")
    # Structured trace line (ADR 0009 Phase 3) — metadata only; failure to trace never fails verify.
    try:
        import importlib.util as _ilu
        _spec = _ilu.spec_from_file_location(
            "aol_trace", str(Path(__file__).resolve().parents[2] / "scripts" / "trace" / "trace.py"))
        _mod = _ilu.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        _mod.emit("aol.qas.verify", verdict=verdict, changed_files=len(files),
                  risk_files=len(risky), scope=args.rng or "worktree",
                  failed=[k for k, (v, _) in results.items() if v == FAIL])
    except Exception:
        pass
    if args.json:
        print(json.dumps({"verdict": verdict, "scope": args.rng or "worktree",
                          "changed_files": len(files), "risk_files": len(risky),
                          "checks": {k: {"verdict": v, "evidence": w} for k, (v, w) in results.items()},
                          "date": date.today().isoformat()}, ensure_ascii=False))
    return {PASS: 0, FAIL: 1, NEEDS_OWNER: 2}[verdict]


if __name__ == "__main__":
    sys.exit(main())
