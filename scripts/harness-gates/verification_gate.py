#!/usr/bin/env python3
"""verification_gate.py — make "done" require evidence, enforced by a hook the model cannot skip.

WHAT
  A PreToolUse hook (matcher: Bash) that intercepts `git commit`. If the change being committed
  touches a RISK-TRIGGER (secrets/env, auth, access-control, DB schema/migrations, dependencies,
  deploy config, the harness itself — .claude/ settings/hooks — or AI metering) it BLOCKS the
  commit UNLESS one of:
    * a verification record (docs/status/verification/*.json) is part of the same commit, or
    * the commit message carries an explicit override tag, default `[gate-ok: <reason>]`.
  Non-risk commits pass silently. This is the enforcement-not-prose design note's "gate-as-artifact": `done` (a commit) REQUIRES
  the verification artifact — a requirement (100% adherence) instead of a prohibition (73%->33%).

WHY
  Measured on this project 2026-07-23: a secrets tool was built, declared done, and the security /
  QAS gates never fired — because firing them was the seat's OWN decision, and prohibition-shaped
  rules decay deep in a session. A hook runs OUTSIDE the model and cannot be skipped (holds even
  under --dangerously-skip-permissions for PreToolUse). Prose lost; a hook does not.
  Full reasoning: docs/design/enforcement-not-prose.md · docs/design/why-tests-pass-but-tools-are-weak.md

INERT BY DEFAULT (the propagation design)
  Reads .claude/harness-gates.json at the repo root. Absent, unreadable, or {"enabled": false}
  => exit 0, silent no-op. This is what lets the SAME hook be registered ONCE at user scope
  (~/.claude/settings.json) yet enforce ONLY in projects that opted in by dropping the config —
  "globally present, locally declinable", honouring the never-mandatory harness rule.

FAIL OPEN, LOUD (deliberate — differs from a containment boundary's fail-closed, and here is why)
  A PROCESS gate is a seatbelt, not a containment wall. If this script itself errors, it must NOT
  lock the maintainer out of committing his own work — that is exactly the "annoying, gets ripped out" failure
  that leaves the APPEARANCE of enforcement with none of it. So on any internal error it WARNS
  loudly (stderr + log) and ALLOWS, and the SessionStart watchdog surfaces that it errored. Set
  "fail_closed": true in config to block-on-error instead. (Containment boundaries fail closed; a
  nag does not — a different job with a different safe-default.)

GOTCHAS — read before changing
  * Detects the commit's file set INCLUDING `git commit -a/-am` (which stages tracked-modified files
    at commit time, so `git diff --cached` alone misses them): the set is (staged) ∪ (tracked-modified
    when -a/--all is present).
  * Commit DETECTION is F2-hardened (see _normalize): it resolves git aliases (`git ci`), adjacent-
    quote concatenation (`git "com""mit"`), and simple same-line variables (`c=commit; git $c`).
    RESIDUAL, stated honestly: constructs only a shell can evaluate ($(...), eval, arbitrary-shell
    aliases) are out of scope by design — this is a seatbelt against an accidental skip, not a barrier
    against an actor deliberately obfuscating to evade its own gate.
  * The override tag is readable only from `-m`/`-F -`/`--message`; an editor-message risk commit with
    no record BLOCKS and asks for `-m` with the tag or a record. That is the "stop and produce
    evidence" default, on purpose.
  * (CLOSED 2026-07-25) v1 accepted the PRESENCE of a well-formed record without checking it
    matched the diff. A record must now NAME every risk-triggering file, carry non-empty
    evidence, and be dated within record_max_age_days — so it cannot be transferred between
    commits. Residual, stated honestly: this proves the record DESCRIBES the diff, not that the
    checks it lists were truly run — that needs an independent record of execution and cannot be
    settled from inside the committing process. See README.md.
  * NEVER prints file contents or diffs; the log carries verdict + counts + matched pattern NAMES only.
  * stdlib only, portable (any python3) — same house style as scripts/prompt-guard/.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path


def _is_executable(p: Path) -> bool:
    """True only if git would actually RUN this hook: it exists AND carries the execute bit.

    Shared by every "is the gate installed?" check in the harness (this module, session_gate,
    and the tests). Kept in one place on purpose: an audit found three independent
    installation checks that each tested mere presence, so all three agreed the gate was healthy
    while git ignored it. One predicate, one truth.
    """
    try:
        return p.is_file() and os.access(p, os.X_OK)
    except Exception:
        return False


CONFIG_REL = ".claude/harness-gates.json"
LOG_REL = "docs/status/verification-gate.log"

#: THE VERDICT VOCABULARY — the gate log's second column, defined in exactly one place.
#:
#: WHY CONSTANTS AND NOT STRING LITERALS (2026-07-27, ported from the orchestration project's
#: 2026-07-26 finding): multiple producers write this log (verification_gate, commit_gate,
#: push_gate) and one consumer counts it (_gate_health in session_gate.py). In the orchestration
#: copy they drifted — the watchdog counted "BLOCKED" while the commit gate wrote "block", so
#: every real block was invisible and the session banner reported a healthy "0 blocked". This
#: tree's watchdog already counts both spellings; the constants keep the vocabulary from forking
#: a THIRD way. GOTCHA: _gate_health() must match these values (legacy "block" included, for old
#: log history). Change a value here and you must change it there.
V_PASS = "pass"            # examined, nothing to answer for
V_BLOCKED = "BLOCKED"      # examined, refused
V_OVERRIDE = "override"    # allowed by an explicit [gate-ok:] tag — self-satisfiable, so COUNTED
V_ERROR = "ERROR"          # the gate itself broke and fail_closed refused the commit
V_FAIL_OPEN = "FAIL-OPEN"  # the gate itself broke and let the commit through UNEXAMINED
V_DISABLED = "disabled"    # gate present but switched off — an opt-out visible to the watchdog


# ---- small helpers ---------------------------------------------------------------------------

def _repo_root() -> Path | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, timeout=5,
        )
        if out.returncode == 0 and out.stdout.strip():
            return Path(out.stdout.strip())
    except Exception:
        pass
    return None


def _trace_emit(operation, **fields):
    """Structured trace line (ADR 0012 §2) — metadata only, never content. Loaded by file
    path; ANY failure degrades to a no-op (observability must never break the gate it observes —
    same fail-open asymmetry as the gate itself, and for the same reason: a broken tracer that
    blocked a commit would get the whole stream ripped out). AOL_TRACE=0 silences it (the suites
    set it so fixture verdicts never enter the real corpus).
    Keep in sync with scripts/trace/trace.py."""
    try:
        import importlib.util as _ilu
        _spec = _ilu.spec_from_file_location(
            "aol_trace", str(Path(__file__).resolve().parents[2] / "scripts" / "trace" / "trace.py"))
        _mod = _ilu.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        return _mod.emit(operation, **fields)
    except Exception:
        return False


def _log(root: Path | None, verdict: str, detail: str = "", gate: str = "pretooluse") -> None:
    """Append-only invocation record — verdict + counts + pattern NAMES only, never contents.

    WHY: without a trace, "ran and found nothing" is indistinguishable from "never ran" — the exact
    ambiguity that cost a diagnosis on 2026-07-23. The SessionStart watchdog reads this to prove the
    gate is alive. Failure to log must never block a commit.

    `gate` names the PRODUCER for the trace stream (ADR 0012): this function is imported by
    commit_gate.py (gate="commit") and push_gate.py (gate="push"), so it is the single wire point
    where every gate verdict also becomes a trace row — emitted ALONGSIDE the log line, never
    instead of it (the log is what the watchdog reads; the trace is what the future retro reads).
    The emitted fields obey this function's own posture: verdict + counts + pattern names only —
    `detail` is already constrained to that by every caller, which is what makes it safe to
    forward verbatim. Never widen a caller's detail to carry file contents or message text.
    """
    try:
        if root is None:
            return
        log = root / LOG_REL
        log.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with log.open("a") as fh:
            fh.write(f"{stamp}\t{verdict}\t{detail}\n")
    except Exception:
        pass
    # Alongside, outside the file-write try: a failed log write must not silence the trace,
    # and a failed trace never raises (fail-open by construction in _trace_emit).
    if root is not None:
        _trace_emit("aol.gate.verdict", gate=gate, verdict=verdict, detail=detail)


def _load_config(root: Path) -> dict | None:
    try:
        cfg = json.loads((root / CONFIG_REL).read_text())
        return cfg if isinstance(cfg, dict) else None
    except Exception:
        return None


def _tokens(cmd: str) -> list[str]:
    """Shell-aware split. punctuation_chars=True splits off  ;  &&  |  ( )  so compound commands and
    `c=commit; git $c` tokenize into separate tokens; posix=True resolves adjacent-quote concatenation
    (`"com""mit"` -> `commit`). Quoted metacharacters stay literal, so a commit MESSAGE containing
    && or ; is NOT split. Falls back to a plain split if the lexer ever chokes."""
    try:
        lex = shlex.shlex(cmd, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        return list(lex)
    except Exception:
        try:
            return shlex.split(cmd, posix=True)
        except Exception:
            return cmd.split()


# Git GLOBAL options that take a value, so the token after them is not the subcommand.
_GIT_GLOBAL_VALUE_OPTS = {
    "-C", "-c", "--work-tree", "--git-dir", "--namespace", "--exec-path", "--super-prefix",
}
_ALIAS_CACHE: dict[str, dict[str, str]] = {}


def _git_commit_aliases(root: Path | None) -> dict[str, str]:
    """{alias-name: expansion} for git aliases that run `commit` — so `git ci` is caught (hardening case). A shell
    alias (`!...`) mentioning commit maps to a bare `commit`. Cached per repo; best-effort, never raises.
    Reads the effective config (repo + global), so a user's real `ci`/`cm` alias is resolved."""
    if root is None:
        return {}
    key = str(root)
    if key in _ALIAS_CACHE:
        return _ALIAS_CACHE[key]
    res: dict[str, str] = {}
    try:
        out = subprocess.run(["git", "-C", str(root), "config", "--get-regexp", r"^alias\."],
                             capture_output=True, text=True, timeout=5)
        for ln in out.stdout.splitlines():
            name_key, _, body = ln.partition(" ")
            name = name_key.split(".", 1)[1] if "." in name_key else ""
            body = body.strip()
            if not name:
                continue
            if body.startswith("!"):
                if re.search(r"\bcommit\b", body):
                    res[name] = "commit"
            elif body.split() and body.split()[0] == "commit":
                res[name] = body
    except Exception:
        pass
    _ALIAS_CACHE[key] = res
    return res


def _resolve_simple_vars(toks: list[str]) -> list[str]:
    """Substitute simple `VAR=value` assignments made earlier on the SAME line into later $VAR /
    ${VAR} tokens — closes `c=commit; git $c`. Deliberately NOT a shell: anything not trivially
    resolvable is left untouched."""
    env: dict[str, str] = {}
    out: list[str] = []
    for t in toks:
        m = re.fullmatch(r"([A-Za-z_]\w*)=(.*)", t)
        if m:
            env[m.group(1)] = m.group(2)
            out.append(t)
            continue
        out.append(re.sub(
            r"\$\{([A-Za-z_]\w*)\}|\$([A-Za-z_]\w*)",
            lambda mm: env.get(mm.group(1) or mm.group(2), mm.group(0)), t))
    return out


def _normalize(cmd: str, root: Path | None) -> list[str]:
    """Tokens with quote-concat resolved (via _tokens), simple $VARs substituted, and commit-aliases
    expanded — so a commit surfaces a literal `commit` token even when written `git ci`,
    `git "com""mit"`, or `c=commit; git $c` (the F2 cases). RESIDUAL, documented not hidden: constructs
    only a shell can evaluate — command substitution `$(...)`, `eval`, aliases bodied in arbitrary
    shell — are NOT executed here. A process seatbelt does not chase an actor obfuscating to evade its
    own gate; that is a different threat from the accidental skip this exists to stop, and internal
    errors still fail open LOUD (never a silent mis-gate)."""
    toks = _resolve_simple_vars(_tokens(cmd))
    aliases = _git_commit_aliases(root)
    if not aliases:
        return toks
    out: list[str] = []
    for t in toks:
        if t in aliases:
            out.extend(_tokens(aliases[t]))   # expand e.g. `ci` -> `commit -a`
        else:
            out.append(t)
    return out


def _git_commit_index(toks: list[str]) -> int:
    """Index of a `commit` token in git-SUBCOMMAND position (after `git` + any global options), or -1
    — so a stray `commit` (a file named commit, a message word) is not mistaken for the subcommand."""
    i = 0
    while i < len(toks):
        if toks[i] == "git" or toks[i].endswith("/git"):
            j = i + 1
            while j < len(toks) and toks[j].startswith("-"):
                j += 2 if toks[j] in _GIT_GLOBAL_VALUE_OPTS else 1
            if j < len(toks) and toks[j] == "commit":
                return j
        i += 1
    return -1


#: Tokens that end one simple command inside a compound one. `_tokens()` emits these separately
#: (punctuation_chars=True), so a segment is everything up to the next separator.
_CMD_SEPARATORS = {"&&", "||", ";", "|", "&", "\n"}


def _commit_segment(toks: list[str]) -> list[str]:
    """The tokens belonging to the `git commit` SIMPLE COMMAND, not the whole compound line.

    WHY (found in real use): the help/dry-run exclusion below used to scan
    the entire token list, so an unrelated neighbour contributed its flags. `git commit -m x &&
    du -h .git` silently disarmed the gate — the `-h` belongs to `du`, but the gate read it as
    `git commit -h` and concluded "this is only a help invocation." Worse, it took the
    not-a-commit path, so nothing was logged: a bypass that leaves no trace.

    Scoping every flag question to the commit's own segment removes the whole class rather than
    the one instance — a neighbouring command can no longer contribute ANY token to a decision
    about the commit.
    """
    i = _git_commit_index(toks)
    if i < 0:
        return []
    seg: list[str] = []
    for t in toks[i:]:
        if t in _CMD_SEPARATORS:
            break
        seg.append(t)
    return seg


def _is_git_commit(toks: list[str]) -> bool:
    """True for a real commit attempt (on NORMALIZED tokens) — including via alias / quote / simple
    variable (hardening case). Excludes --dry-run and help, judged on the COMMIT'S OWN segment (see
    _commit_segment): a neighbouring command's flags must never speak for the commit."""
    if _git_commit_index(toks) < 0:
        return False
    seg = _commit_segment(toks)
    if "--dry-run" in seg or "--help" in seg or "-h" in seg:
        return False
    return True


# Commit options that consume the NEXT token as their value — so that token is not a pathspec.
_VALUE_OPTS = {
    "-m", "--message", "-F", "--file", "-C", "--reuse-message", "-c", "--reedit-message",
    "--author", "--date", "-t", "--template", "--fixup", "--squash", "--trailer",
    "--cleanup", "-u", "--untracked-files", "-S", "--gpg-sign",
}


def _pathspecs(toks: list[str]) -> list[str]:
    """Pathspecs after `git commit` — the args that make `git commit <file>` commit working-tree
    content WITHOUT staging (which `git diff --cached` would otherwise miss). Everything after a bare
    `--` is a pathspec; before it, a bare non-option token that is not a value-option's value is too."""
    ci = _git_commit_index(toks)
    if ci < 0:
        return []
    args, specs, i, after_ddash = toks[ci + 1:], [], 0, False
    while i < len(args):
        t = args[i]
        if after_ddash:
            specs.append(t); i += 1; continue
        if t == "--":
            after_ddash = True; i += 1; continue
        if t.startswith("--") and "=" in t:
            i += 1; continue                    # --opt=value, self-contained
        if t in _VALUE_OPTS:
            i += 2; continue                    # skip option AND its value token
        if t.startswith("-"):
            i += 1; continue                    # any other option (incl. -m"msg" combined)
        specs.append(t); i += 1                 # bare token => pathspec
    return specs


def _porcelain_paths(root: Path) -> set[str]:
    """Every changed path git sees — staged, tracked-modified, AND untracked. Handles the rename
    `old -> new` form. Used when the command stages in the SAME line (`git add -A && git commit`),
    where nothing is staged yet at PreToolUse time, so `git diff --cached` alone reports nothing."""
    out: set[str] = set()
    try:
        r = subprocess.run(["git", "-C", str(root), "status", "--porcelain"],
                           capture_output=True, text=True, timeout=8)
        for ln in r.stdout.splitlines():
            path = ln[3:] if len(ln) > 3 else ""
            if " -> " in path:  # rename/copy: take the destination
                path = path.split(" -> ", 1)[1]
            path = path.strip().strip('"')
            if path:
                out.add(path)
    except Exception:
        pass
    return out


def _commit_files(root: Path, cmd: str, toks: list[str]) -> set[str]:
    """Repo-relative paths this commit will include: staged, plus tracked-modified when -a/--all,
    plus pathspec targets (`git commit <file>`), plus — when the SAME command stages first
    (`git add ... && git commit`) — the full working-tree change set. `toks` are the NORMALIZED tokens
    (aliases/quotes/vars already resolved). Over-inclusion only ever causes MORE blocking, never less —
    fail-safe."""
    files: set[str] = set()

    def _names(args: list[str]) -> list[str]:
        try:
            out = subprocess.run(
                ["git", "-C", str(root)] + args,
                capture_output=True, text=True, timeout=8,
            )
            return [ln.strip() for ln in out.stdout.splitlines() if ln.strip()]
        except Exception:
            return []

    files.update(_names(["diff", "--cached", "--name-only"]))
    if any(t in ("-a", "--all") or (t.startswith("-") and not t.startswith("--") and "a" in t)
           for t in toks):
        files.update(_names(["diff", "--name-only"]))  # tracked-but-unstaged modifications
    specs = _pathspecs(toks)
    if specs:  # git commit <pathspec>: working-tree content committed without staging (hardening case)
        files.update(_names(["diff", "--name-only", "--"] + specs))
    # F1b (caught live 2026-07-24): `git add ... && git commit` in one Bash command stages AFTER this
    # hook inspects, so nothing is in the index yet. Detect the staging step and use the full change
    # set instead — the single most common commit form must not slip through.
    if re.search(r"\bgit\s+add\b", cmd):
        files.update(_porcelain_paths(root))
    return files


def _risk_matches(files: set[str], patterns: list[str]) -> list[str]:
    """Names of the risk patterns that any committed path matches (for a readable, safe log)."""
    hit: list[str] = []
    for pat in patterns:
        try:
            rx = re.compile(pat, re.IGNORECASE)
        except re.error:
            continue
        if any(rx.search(f) for f in files):
            hit.append(pat)
    return hit


def _risk_files(files: set[str], patterns: list[str]) -> set[str]:
    """The committed paths that actually tripped a risk pattern — what a record must account for."""
    out: set[str] = set()
    for pat in patterns:
        try:
            rx = re.compile(pat, re.IGNORECASE)
        except re.error:
            continue
        out |= {f for f in files if rx.search(f)}
    return out


def _record_problems(root: Path, files: set[str], risky: set[str],
                     verification_dir: str, max_age_days: int) -> list[str]:
    """
    Why the committed verification record does NOT cover this diff. Empty list = it does.

    ANTI-RUBBER-STAMP (the v1 gap, closed 2026-07-25 — the maintainer's recorded must-fix).
    v1 accepted the mere PRESENCE of a well-formed record, so any record satisfied any diff: an
    old file could be re-staged, or a fresh one written that described entirely different work,
    and the gate would wave it through. It had no way to tell evidence from paperwork. Caught in
    practice the same day — the rule-owner-registry commit was gated, a record was hand-written,
    and the gate accepted it without ever checking the two were about the same thing.

    A record now has to be BOUND to this diff on three axes:
      1. SHAPE   — `diff`, `checks` (non-empty list), and `evidence` are all present and non-trivial.
                   `evidence` is what distinguishes "I verified it" from "I ran something".
      2. COVERAGE— every risk-triggering path is NAMED in the record (full path or basename).
                   This is the load-bearing one: it makes a record non-transferable between diffs,
                   which is precisely what a rubber stamp needs to be.
      3. FRESHNESS— `date` parses and is within max_age_days. Stops an old record from being
                   resurrected to cover new work.

    Honest residual: this proves the record DESCRIBES this diff, not that the described checks were
    truly run. That last step can't be settled from inside the committing process — it needs an
    independent record of the check's execution. Overclaiming here would recreate the very problem.
    """
    vdir = verification_dir.rstrip("/") + "/"
    candidates: list[tuple[str, dict]] = []
    for f in sorted(files):
        if not (f.startswith(vdir) and f.endswith(".json")):
            continue
        if (root / f).is_symlink():  # a committed symlink could point outside the repo (hardening case)
            continue
        try:
            rec = json.loads((root / f).read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(rec, dict):
            candidates.append((f, rec))

    if not candidates:
        return [f"no verification record under {vdir} is part of this commit"]

    problems: list[str] = []
    for name, rec in candidates:
        why = _one_record_problems(rec, risky, max_age_days)
        if not why:
            return []  # one fully-binding record is enough
        problems.append(f"{name}: " + "; ".join(why))
    return problems


def _one_record_problems(rec: dict, risky: set[str], max_age_days: int,
                         asof: date | None = None) -> list[str]:
    """The specific ways a single record fails to bind. See _record_problems for the rationale.

    `asof` is the day freshness is measured FROM (default: today). The commit-time gate always
    uses today; the pre-push re-scan (push_gate.py, D30) passes each commit's own date instead —
    a record that was fresh when its commit was made must not go stale in the window between
    commit and push, or every push of week-old gated history would false-block.

    ⚠️ STALENESS AND FUTURE-DATING ARE TWO DIFFERENT QUESTIONS — do not re-conflate them
    (fix 2026-07-29, reported by a downstream project that hit it for real). They ask:
      * staleness    — "was this evidence current WHEN THE COMMIT WAS MADE?"  → measured vs `asof`.
      * future-dating— "does this record claim a day that has not happened?"  → an ANTI-FRAUD
                       check, and it can only ever mean TODAY.
    v1 derived both from `age` (i.e. both vs `asof`), which made the gate's own documented repair
    path impossible: `push_gate.py` tells you to "add a verification record in a NEW commit on top
    (no history rewrite needed)", but such a record is NECESSARILY dated later than the commit it
    vouches for, so it failed as "in the future". The only remaining exit was rewriting already-
    published history — precisely what the no-rewrite path exists to avoid.
    """
    why: list[str] = []

    if not isinstance(rec.get("diff"), str) or not rec["diff"].strip():
        why.append('"diff" is missing or empty')
    checks = rec.get("checks")
    if not isinstance(checks, list) or not [c for c in checks if isinstance(c, str) and c.strip()]:
        why.append('"checks" must be a non-empty list of statements')
    if not isinstance(rec.get("evidence"), str) or not rec["evidence"].strip():
        why.append('"evidence" is missing or empty — name the command(s) you actually ran')

    # COVERAGE: the record must name every path that tripped a trigger. Basename counts, so a
    # record may refer to "rule_owners_test.py" without repeating the full path every time.
    blob = json.dumps(rec, ensure_ascii=False)
    unnamed = sorted(f for f in risky if f not in blob and Path(f).name not in blob)
    if unnamed:
        shown = ", ".join(unnamed[:4]) + (f" (+{len(unnamed) - 4} more)" if len(unnamed) > 4 else "")
        why.append(f"does not mention the risk-triggering file(s): {shown}")

    # FRESHNESS: an old record cannot vouch for new work.
    raw = rec.get("date")
    if not isinstance(raw, str) or not raw.strip():
        why.append('"date" is missing (YYYY-MM-DD)')
    else:
        try:
            rec_date = date.fromisoformat(raw.strip()[:10])
        except ValueError:
            why.append(f'"date" is not YYYY-MM-DD: {raw!r}')
        else:
            age = ((asof or date.today()) - rec_date).days
            if age > max_age_days:  # stale — measured against the commit's own date
                why.append(f"is {age} days old (max {max_age_days}) — write a record for THIS change")
            elif rec_date > date.today():  # fraud — a day that has not happened yet
                why.append(f'"date" is in the future: {raw}')
    return why


def _message_override(cmd: str, tag_re: str) -> bool:
    """True if the commit -m/--message text carries the override tag."""
    toks = _tokens(cmd)
    msg_parts: list[str] = []
    i = 0
    while i < len(toks):
        t = toks[i]
        if t in ("-m", "--message") and i + 1 < len(toks):
            msg_parts.append(toks[i + 1]); i += 2; continue
        if t.startswith("--message="):
            msg_parts.append(t.split("=", 1)[1])
        elif t.startswith("-m") and len(t) > 2:
            msg_parts.append(t[2:])
        i += 1
    try:
        rx = re.compile(tag_re, re.IGNORECASE)
    except re.error:
        return False
    return any(rx.search(m) for m in msg_parts)


# ---- entry -----------------------------------------------------------------------------------

# Conservative default risk-trigger PATH patterns (see the risk triggers listed in AGENTS.md). Deliberately
# tight: better to occasionally miss than to nag, because a gate that nags gets disabled. Widen in
# .claude/harness-gates.json, never here.
_DEFAULT_PATTERNS = [
    r"\.env($|\.)", r"(^|/)secrets?/", r"\.key$", r"\.pem$",
    r"(^|/)\.claude/", r"settings\.json$", r"(^|/)hooks?/",
    # git-hooks/ carries the SHIMS that invoke the gate. Leaving it out (found 2026-07-26 in the
    # orchestration project, confirmed here) meant the four-line wrapper could be rewritten
    # ungated while the gate it calls was protected — guarding the vault, leaving the door
    # unguarded. `(^|/)hooks?/` above does not cover it: the segment is "git-hooks".
    r"(^|/)scripts/(prompt-guard|harness-gates|git-hooks)/",
    r"auth", r"credential", r"access.?control", r"permission",
    r"migration", r"schema", r"(^|/)requirements\.txt$", r"package\.json$",
    r"deploy", r"metering", r"billing",
]


def _commit_gate_installed(root) -> bool:
    """True when the commit-msg gate is wired via core.hooksPath and its script is readable.

    This is a FACT about the repository, not an inference about a command string — which is the
    whole point. The old gate made a security decision by parsing bash and lost ~10 times. This
    one decides on something git can be asked directly, so no quoting, alias or heredoc trick can
    change the answer.
    """
    try:
        out = subprocess.run(["git", "-C", str(root), "config", "--get", "core.hooksPath"],
                             text=True, capture_output=True, check=False).stdout.strip()
    except Exception:
        return False
    if not out:
        return False
    hooks = (root / out) if not Path(out).is_absolute() else Path(out)
    # EXECUTABLE, not merely present. Git silently REFUSES to run a non-executable hook (it prints
    # only an `advice.ignoredHook` hint), so `.is_file()` reported a healthy gate in a repo where
    # no gate ran at all — a .env commit with no record landed, unlogged, tripwire silent
    # (an audit finding). Mode 0644 is what an agent file-write, `unzip` without -X, or
    # a core.fileMode=false checkout produces, so this is the common case, not an exotic one.
    return _is_executable(hooks / "commit-msg") and (
        root / "scripts" / "harness-gates" / "commit_gate.py").is_file()


def main() -> None:
    """PreToolUse tripwire.

    ROLE CHANGE (the maintainer, 2026-07-25): enforcement moved to the commit-msg hook (commit_gate.py).
    This no longer tries to decide whether a bash command is a commit — that inference is what
    an audit bypassed ~10 times. It now answers one reliable question: IS THE REAL GATE INSTALLED?

      * installed  -> exit 0 immediately. The commit-msg hook is authoritative; a second opinion
                      derived from string-parsing could only ever be wrong in a new way.
      * NOT installed -> fall through to the legacy parser below, as a transition net. An absent
                      gate with the old parser is worse than the new gate, but far better than no
                      gate at all while a project is mid-migration.

    It blocks on a FACT (hook wiring), never on a guess.
    """
    root = _repo_root()
    if root is not None and _commit_gate_installed(root):
        return  # the commit-msg gate owns enforcement here
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        payload = {}
    if not isinstance(payload, dict):  # a top-level array/scalar must not crash into fail-open (hardening case)
        payload = {}

    # Inert by default: only projects that opted in (config with enabled=true) are gated.
    cfg = _load_config(root) if root else None
    if not cfg or not cfg.get("enabled"):
        sys.exit(0)

    fail_closed = bool(cfg.get("fail_closed", False))
    patterns = cfg.get("risk_patterns") or _DEFAULT_PATTERNS
    verification_dir = cfg.get("verification_dir", "docs/status/verification")
    tag_re = cfg.get("override_tag_regex", r"\[gate-ok:[^\]]+\]")
    # How old a verification record may be and still vouch for a commit. Short by design:
    # evidence is written FOR a change, so a record older than a few days is describing
    # different work. Widen in .claude/harness-gates.json if a review legitimately spans days.
    try:
        max_record_age = int(cfg.get("record_max_age_days", 3))
    except (TypeError, ValueError):
        max_record_age = 3

    try:
        tool = payload.get("tool_name") or payload.get("toolName") or ""
        tin = payload.get("tool_input") or payload.get("toolInput") or {}
        cmd = str(tin.get("command", "")) if isinstance(tin, dict) else ""

        toks = _normalize(cmd, root)
        if tool != "Bash" or not _is_git_commit(toks):
            sys.exit(0)  # not a commit — nothing to gate

        # Reaching here means a COMMIT is happening with the commit-msg gate NOT installed —
        # that absence must be LOUD (the tripwire's whole job), not silently absorbed by the
        # legacy fallback. Warned only on actual commits, so ordinary Bash calls stay silent.
        # (found by audit)
        print("⚠️  commit-msg gate NOT installed — legacy fallback gating this commit. "
              "Fix: git config core.hooksPath scripts/git-hooks", file=sys.stderr)

        files = _commit_files(root, cmd, toks)
        if not files:
            _log(root, "pass", "no-files")
            sys.exit(0)

        matched = _risk_matches(files, patterns)
        if not matched:
            _log(root, "pass", f"clean {len(files)}f")
            sys.exit(0)  # the common case: not risk-triggering -> silent

        risky = _risk_files(files, patterns)
        record_why = _record_problems(root, files, risky, verification_dir, max_record_age)
        if not record_why:
            _log(root, "pass", f"record {len(matched)}pat")
            sys.exit(0)
        if _message_override(cmd, tag_re):
            # The override is the LAST resort, not a peer of the record. Log it as its own verdict
            # so `grep override` over the log shows exactly how often evidence was skipped.
            _log(root, "override", f"{len(matched)}pat")
            sys.exit(0)

        _log(root, "BLOCKED", ",".join(matched[:6]))
        detail = "\n".join(f"      · {w}" for w in record_why[:4])
        print(
            "\n⛔ verification gate: this commit changes risk-triggering files without evidence "
            "that covers them. NOT COMMITTED.\n"
            f"  Risk-triggers touched: {', '.join(matched[:6])}\n"
            f"  Risk-triggering file(s): {', '.join(sorted(risky)[:6])}\n\n"
            "  Why the record does not cover this change:\n"
            f"{detail}\n\n"
            "  Before this lands, do ONE of:\n"
            f"   1. Write a record at {verification_dir}/<slug>.json and include it in THIS commit.\n"
            '      Required: "diff", "checks" (list), "evidence" (what you ran), "date" (today),\n'
            "      and it must NAME each risk-triggering file above — a record that doesn't name\n"
            "      them is a record that could belong to any commit, which is a rubber stamp.\n"
            "   2. If you have genuinely verified another way, override explicitly:\n"
            '      -m "... [gate-ok: the specific reason]"   (logged as an override, not a pass)\n\n'
            "  This gate fires only on risk-triggering diffs; ordinary commits pass silently.\n"
            "  Rationale + how to tune: scripts/harness-gates/README.md",
            file=sys.stderr,
        )
        sys.exit(2)

    except Exception as exc:  # never lock the maintainer out on a gate bug
        _log(root, "ERROR", type(exc).__name__)
        if fail_closed:
            print(f"\n⛔ verification gate errored and fail_closed is set: {exc}\n"
                  "  Set \"fail_closed\": false in .claude/harness-gates.json to allow-on-error.",
                  file=sys.stderr)
            sys.exit(2)
        print(f"\n⚠️  verification gate errored ({type(exc).__name__}); ALLOWING this commit. "
              "The SessionStart watchdog will flag this. Fix: scripts/harness-gates/verification_gate.py",
              file=sys.stderr)
        sys.exit(0)


if __name__ == "__main__":
    main()
