#!/usr/bin/env python3
"""verify.py — the mechanical half of the Definition of Done (ADR 0009 Phase 1, D23).

WHAT
  Walks the Definition of Done's nine items (your project's done-bar — the nine checks D1-D9 below) and answers each one MECHANICALLY where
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
                             that BINDS to this change, judged by the SAME function the commit and
                             push gates run (verification_gate._one_record_problems) — shape,
                             coverage of EVERY changed risk file, freshness, failure_class,
                             expectation, detector denominator. The "criteria truly met" half is
                             the owner's → NEEDS-OWNER whenever the record half passes only formally.
                             (Tightened 2026-08-04 by the owner: it used to accept PARTIAL coverage
                             and a future-dated record. See _binding_record.)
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
  * Risk patterns are IMPORTED from verification_gate._DEFAULT_PATTERNS and RESOLVED by
    verification_gate.resolve_risk — edit THERE, never here (rule-owners: one address per rule; a
    second copy is the drift the 2026-07-25 audit found).
  * THIS FILE NO LONGER JUDGES A VERIFICATION RECORD. It builds the context and calls
    verification_gate._one_record_problems. Four consumers with four private judges is a
    disjunction — the record passes if the weakest says yes — and that is exactly how a
    future-dated record with empty `checks` and empty `evidence` passed /qas-gate while the commit
    gate refused it (independent review 2026-08-03, H1). Do not reintroduce a local check here;
    add it to the shared judge, where every consumer inherits it.
  * stdlib only, portable python3 — house style of scripts/harness-gates/ and scripts/prompt-guard/.
  * Mutation-tested by scripts/qas/verify_test.py: every check is PROVEN able to fail. A check
    that cannot fail reports safety it does not provide.
"""
from __future__ import annotations

import argparse
import errno
import fcntl
import json
import os
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

# One canonical risk-pattern list AND one canonical record judge (see GOTCHAS above).
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "harness-gates"))
from verification_gate import (  # noqa: E402
    _DEFAULT_PATTERNS, _learning_adopted, _one_record_problems, _registry_from_worktree,
    effective_patterns,
    resolve_risk, _load_config as _load_gate_config,
)

CONFIG_REL = ".claude/qas-verify.json"
RECORDS_REL = "docs/status/verification"

#: Whole-run lock shared with scripts/qas/run_suites.py. BOTH tools shell out to the same suites,
#: and two of those suites (rule_owners_test, prompt_guard_mutation_test) corrupt real repo files
#: and restore what they read. Two overlapping runs therefore race on AGENTS.md / CLAUDE.md /
#: rule-owners.json: run B snapshots the text run A has mid-corruption and "restores" it, leaving
#: the corruption permanently on disk — and it reads afterwards as an ordinary edit. D2 is the only
#: part of this verifier that runs suites, so the lock is held around D2 and nothing else.
#: KEEP IN SYNC with run_suites.py's LOCK_REL — run_suites_test.py asserts the two literals match,
#: because two tools locking two different paths is mutual exclusion that silently is not.
LOCK_REL = ".claude/.run_suites.lock"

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


def _acquire_suite_lock(root: Path) -> tuple[bool, object]:
    """Take the shared whole-run suite lock. Returns (True, fd) or (False, reason-string).

    Non-blocking on purpose: waiting would make a `verify.py` run hang for as long as somebody
    else's suite run takes, and a verifier that appears to hang is a verifier people kill. Refusing
    with a reason is the honest outcome. flock is released by the OS when the process dies, so a
    crashed run never leaves a stale lock for a human to clear — which matters, because a lock that
    must be cleared by hand gets deleted from the workflow within a week.
    """
    path = root / LOCK_REL
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(path), os.O_CREAT | os.O_RDWR, 0o644)
    except OSError as e:
        return False, f"cannot open the suite lock {LOCK_REL} ({e})"
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as e:
        os.close(fd)
        if e.errno not in (errno.EAGAIN, errno.EACCES):
            return False, f"suite lock {LOCK_REL} unusable ({e})"
        return False, (f"another suite run holds {LOCK_REL} — refusing to run the suites beside it "
                       f"(overlapping runs can permanently corrupt files a suite is mid-restore on)")
    os.ftruncate(fd, 0)
    os.pwrite(fd, str(os.getpid()).encode(), 0)
    return True, fd


def _repo_root() -> Path:
    rc, out = _run(["git", "rev-parse", "--show-toplevel"], Path.cwd())
    if rc != 0:
        print("verify.py: not inside a git repository", file=sys.stderr)
        sys.exit(1)
    return Path(out.strip())


def _change_set(root: Path, rng: str | None) -> list[str]:
    """Repo-relative changed paths: working tree vs HEAD by default, or a committed --range.

    THE VERIFIER'S OWN LOCK FILE IS NEVER PART OF "THE CHANGE" (found 2026-08-04 while tightening
    D1 to the shared record judge). `_acquire_suite_lock` creates `.claude/.run_suites.lock`, and
    the default scope includes untracked files — so in any project that has not gitignored it, the
    verifier's own runtime artefact appeared as an untracked change under `.claude/`, which is a
    risk-trigger pattern. Every subsequent run then demanded a verification record naming the lock
    file, and no honest record can name it: a tool that manufactures the very finding it reports is
    FC-016. This repo's .gitignore already covers it; an adopting project should not have to know
    that, so the exclusion lives in the mechanism.
    """
    if rng:
        rc, out = _run(["git", "diff", "--name-only", rng], root)
        return sorted(p for p in out.splitlines() if p.strip()) if rc == 0 else []
    files: set[str] = set()
    for args in (["git", "diff", "--name-only", "HEAD"],
                 ["git", "ls-files", "--others", "--exclude-standard"]):
        rc, out = _run(args, root)
        if rc == 0:
            files.update(p for p in out.splitlines() if p.strip())
    files.discard(LOCK_REL)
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


def _match_paths(files: list[str], patterns: list[str]) -> list[str]:
    """Changed paths matching any of `patterns` (regex). Used ONLY for D6's `ai_paths`.

    It is deliberately NOT used for risk triggers any more: those come from
    verification_gate.resolve_risk, which is the one resolution every gate shares. A private
    second implementation of "which files are risky" is how /qas-gate and the commit gate ended up
    disagreeing about the same diff.
    """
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


def _binding_record(root: Path, risk: object, max_age_days: int) -> tuple[str | None, str]:
    """The verification record that BINDS to this change; (None, why) if there is none.

    ⚠️ THIS FUNCTION NO LONGER JUDGES A RECORD. It finds candidates and asks
    verification_gate._one_record_problems — the same judge the commit gate, the push gate and the
    PreToolUse fallback use. Its only remaining job is to build the CONTEXT that judge needs.

    WHY THE PRIVATE JUDGE WAS DELETED (ruled by the maintainer, 2026-08-04, away-queue rank 41; independent
    review 2026-08-03, H1). The old `_fresh_record` re-implemented freshness and coverage and
    checked neither `checks`, `evidence`, nor future-dating. Its freshness predicate went NEGATIVE
    for a future date — `date.today() - d <= timedelta(days=max_age)` is true for any d after
    today — so a record dated 2099-01-01 was fresh forever. The cheapest green /qas-gate was
    therefore one future-dated record with empty `checks` and empty `evidence`: a record the commit
    gate flatly refuses. Four consumers of one artefact with four private definitions of valid is a
    DISJUNCTION — the record passes if the WEAKEST consumer says yes, and the agent picks which
    consumer to invoke.

    IT IS A DELIBERATE TIGHTENING, NOT A REFACTOR. The old scorer accepted PARTIAL coverage ("names
    at least one changed risk file") and preferred whichever record named the most; the shared
    judge demands that EVERY risk file be named, exactly as the commit gate does. Records that
    passed /qas-gate before this change and fail after it are the point: they would have been
    refused at the commit boundary minutes later. The maintainer took this call because it changes what
    /qas-gate certifies, which is not an implementer's decision.

    WHAT THIS PATH STILL APPROXIMATES, stated rather than hidden: it reads records and the
    failure-class registry from the WORKTREE, because /qas-gate runs before anything is staged. The
    gate reads the INDEX. That is weaker by one documented bypass (write it, never stage it), and
    it is the same approximation this verifier already makes for the change set itself.

    `risk` is a verification_gate.ChangeRisk for the change set — one resolution shared with every
    gate, so `risky` and `detector_hits` here are the same sets the commit boundary would compute.
    Candidates are ordered newest-first with the filename as a deterministic tie-break, so the
    answer never depends on readdir order.
    """
    rec_dir = root / RECORDS_REL
    if not rec_dir.is_dir():
        return None, "no records directory"
    cands: list[tuple[str, str, dict]] = []
    for p in sorted(rec_dir.glob("*.json")):
        try:
            rec = json.loads(p.read_text())
        except Exception:
            continue
        if isinstance(rec, dict):
            cands.append((str(rec.get("date", "")), p.name, rec))
    if not cands:
        return None, f"no readable record under {RECORDS_REL}/"
    cands.sort(key=lambda t: (t[0], t[1]), reverse=True)   # newest first, deterministic ties

    ctx = dict(learning_adopted=_learning_adopted(root),
               classes=_registry_from_worktree(root),
               detector_hits=risk.detector_hits,
               detector_floor=risk.detector_floor)
    best: tuple[int, str, list[str]] | None = None
    for _, name, rec in cands:
        verdict = _one_record_problems(rec, risk.risky, max_age_days, **ctx)
        if not verdict.problems:
            return name, f"ok ({len(risk.risky)} risk file(s) named)" + verdict.note()
        if best is None or len(verdict.problems) < best[0]:
            best = (len(verdict.problems), name, verdict.problems)
    # Say WHICH bind failed, on the CLOSEST record. Reporting every candidate's problems would bury
    # the one the author is most likely fixing; reporting only a count would send them to guess.
    # Naming the wrong reason is FC-016 — a detector describing its own refusal as a different,
    # external condition — which is what "names no risk file" did for a missing failure_class.
    _, name, problems = best                                          # type: ignore[misc]
    return None, (f"no record BINDS to this change ({len(cands)} checked). Closest is {name}: "
                  + "; ".join(problems[:4]))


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
    # ONE risk-and-detector resolution, shared with every gate (verification_gate.resolve_risk).
    # Patterns come from THIS tool's config (project value); detector_paths/detector_floor come from
    # the gate config, which is their single declaration — the same split the two tools have always
    # had, now expressed once instead of assembled twice.
    gate_cfg = _load_gate_config(root)
    risk = resolve_risk(set(files), gate_cfg,
                        patterns=effective_patterns(cfg))
    risky = sorted(risk.risky)
    na = set(cfg.get("not_applicable", []))

    # D2 — validation actually run (run first: everything else is moot when the build is red)
    if args.skip_validation:
        results["D2-validation"] = (SKIP, "--skip-validation (structural pass only)")
    else:
        suites = cfg.get("validation", [])
        if not suites:
            results["D2-validation"] = (FAIL, "config lists no validation commands")
        else:
            held, lock_fd = _acquire_suite_lock(root)
            if not held:
                # Refusing is the safe verdict, not a courtesy: running anyway is the path that
                # permanently corrupts AGENTS.md/CLAUDE.md (see LOCK_REL). A FAIL here means
                # "cannot judge right now", which is honest; a PASS would be a green earned while
                # another run was mid-corruption.
                results["D2-validation"] = (FAIL, lock_fd)
            else:
                try:
                    fails, ran = [], []
                    for s in suites:
                        rc, out = _run(s["cmd"], root, timeout=int(s.get("timeout", 120)))
                        tail = out.strip().splitlines()[-1] if out.strip() else ""
                        ran.append(f"{s['name']}: rc={rc}")
                        if rc != 0:
                            fails.append(f"{s['name']} (rc={rc}: {tail[:120]})")
                    results["D2-validation"] = (FAIL, "; ".join(fails)) if fails else (PASS, "; ".join(ran))
                finally:
                    os.close(lock_fd)

    # D1 — acceptance evidence (mechanical half) + D3 — security gate on risk triggers
    rec_name, rec_why = _binding_record(root, risk, int(cfg.get("record_max_age_days", 3)))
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
    ai_hit = _match_paths(files, cfg.get("ai_paths", []))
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

    # D10 — detector real-input denominator. Definition-of-Done item 10 ("an acceptance case must
    # use input the BUILDER DID NOT AUTHOR") is satisfiable by a corpus of size ZERO when the
    # artefact is a detector over natural input — measured 2026-08-01: real_shapes_test.py evaluated
    # 0 real credentials and exited 0 while named as validation evidence here.
    #
    # ⚠️ THIS COPY IS ADVISORY. The ENFORCING copy is in the commit gate, which is a live hook;
    # verify.py has no automatic trigger and runs when the seat chooses to run it, so teeth placed
    # here would be a control that must be invited (the enforcement-not-prose design note). ADR 0009 phase 1 scoped this
    # verifier to the then-9 items; item 10 postdates it (2026-07-30), which is why this is D10.
    #
    # IT NO LONGER RE-JUDGES THE RECORD (round-5 H1). `_binding_record` passes `risk.detector_hits`
    # into the SHARED validator, so a record it accepted has already satisfied the real-input rule
    # for exactly these detector files. Re-running _detector_problems here would be a second
    # opinion that can disagree with the first — the defect class this whole round is fixing. What
    # is left is reporting: which of the three states this change is in.
    if not risk.detector_hits and not _load_gate_config(root):
        results["D10-detector-real-input"] = (SKIP, "no .claude/harness-gates.json — no detector_paths declared")
    elif not risk.detector_hits:
        results["D10-detector-real-input"] = (SKIP, "change touches no declared detector path")
    elif not rec_name:
        results["D10-detector-real-input"] = (
            FAIL, f"{len(risk.detector_hits)} detector file(s) changed and {rec_why}")
    else:
        results["D10-detector-real-input"] = (
            PASS, f"{len(risk.detector_hits)} detector file(s); record {rec_name} states a "
                  f"real-input denominator at or above the floor of {risk.detector_floor} "
                  f"(judged by verification_gate._one_record_problems, the same code the gate runs)")

    # ---- verdict + report -----------------------------------------------------------------
    order = ["D1-acceptance-evidence", "D2-validation", "D3-security-gate", "D4-no-secrets",
             "D5-ui", "D6-ai-golden", "D7-documented", "D8-master-updated", "D9-no-stop-assumed",
             "D10-detector-real-input"]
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
