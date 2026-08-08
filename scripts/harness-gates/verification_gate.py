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
import unicodedata
from datetime import date, datetime, timezone
from pathlib import Path
from typing import NamedTuple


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


class BadRiskPattern(ValueError):
    """A configured risk pattern does not compile, so the policy cannot be evaluated.

    Raised rather than skipped (2026-08-06, ported from the orchestration project). Both helpers
    below used to do `except re.error: continue`, silently dropping the broken pattern — so an
    all-malformed list matched nothing and the gate reported `pass`. Not ERROR, not FAIL-OPEN: a
    clean pass, indistinguishable from a genuinely safe commit and counted as healthy by the
    watchdog. Same failure this harness already closed for CRASHES, reached through a different
    door: a typo in config instead of an exception in code.

    Skipping is unsafe even when the OTHER patterns compile — you cannot know whether the broken one
    was the pattern that mattered. Callers already wrap evaluation in a fail_closed-aware handler, so
    raising routes a typo to the project's declared error policy instead of to silence.
    """


def compile_patterns(patterns: list[str]) -> list[tuple[str, "re.Pattern[str]"]]:
    """(pattern, compiled) for each configured pattern — or raise BadRiskPattern naming the bad one.

    The single place a risk pattern becomes a matcher, so raise-don't-skip cannot be re-implemented
    differently per call site (it already had been: scripts/qas/verify.py carried its own copy)."""
    out: list[tuple[str, "re.Pattern[str]"]] = []
    for pat in patterns:
        try:
            out.append((pat, re.compile(pat, re.IGNORECASE)))
        except re.error as e:
            raise BadRiskPattern(
                f"risk pattern {pat!r} is not a valid regex ({e}). The gate cannot evaluate its own "
                f"policy, so it refuses to report a verdict on it. Fix it in "
                f".claude/harness-gates.json.") from e
    return out


def effective_patterns(cfg: dict | None) -> list[str]:
    """Risk patterns in force: the built-in defaults ALWAYS, plus whatever the project adds.

    THE BUG THIS FIXES (2026-08-06). Call sites read `cfg.get("risk_patterns") or _DEFAULT_PATTERNS`,
    which REPLACES the defaults the moment a project sets the key — while both documented contracts
    say the opposite ("Add project-specific paths here to WIDEN" in the shipped config;
    "Widen in .claude/harness-gates.json, never here" on _DEFAULT_PATTERNS). A project following its
    own documentation therefore stopped gating .env, secrets/, .claude/, settings.json, hooks/,
    scripts/git-hooks/, scripts/qas/, scripts/learning/, auth, migration, deploy and billing — every
    omission this list was painstakingly extended to cover, undone by one config key.

    It hid because the only test of the key used the ABSENT case, and the fixtures themselves SET it.

    Order is defaults-first so a log naming the matched pattern reads predictably; duplicates dropped.
    """
    extra = (cfg or {}).get("risk_patterns") or []
    if not isinstance(extra, list):
        raise BadRiskPattern(
            f"risk_patterns must be a list of regex strings, got {type(extra).__name__}")
    clean = [p for p in extra if isinstance(p, str)]
    # NARROWING IS STILL POSSIBLE — but it must now be ASKED FOR BY NAME. This repo genuinely needs
    # it: _detector_repo() narrows the risk list so it cannot overlap the detector paths, which is
    # what makes "a detector triggers on its own" a real assertion rather than an accident. The
    # defect was never that narrowing existed; it was that narrowing was the SILENT DEFAULT of a key
    # documented as additive. So the safe behaviour is the default and the sharp one is explicit,
    # visible in config, and greppable. A consumer that truly wants a floor below the built-ins now
    # says so in a line a reviewer can see.
    # ...and the escape may never evaluate to NOTHING. `risk_patterns_replace: true` with an empty
    # or absent list would mean "replace the built-in floor with no patterns at all", i.e. a gate
    # that matches nothing and reports `pass` on everything — the very defect this function exists
    # to close, re-entered through its own escape hatch. Caught by this repo's own suite within
    # minutes of the escape being added (two cases that pop risk_patterns to test the fallback).
    # Replacing with nothing is never a legitimate ask; disabling the gate is what `enabled: false`
    # is for, and that path is itself gated.
    if (cfg or {}).get("risk_patterns_replace") is True and clean:
        return clean
    seen = set(_DEFAULT_PATTERNS)
    return [*_DEFAULT_PATTERNS, *[p for p in clean if not (p in seen or seen.add(p))]]


def _risk_matches(files: set[str], patterns: list[str]) -> list[str]:
    """Names of the risk patterns that any committed path matches (for a readable, safe log).

    Raises BadRiskPattern if any pattern does not compile — see that class for why not skipping."""
    return [pat for pat, rx in compile_patterns(patterns) if any(rx.search(f) for f in files)]


def _risk_files(files: set[str], patterns: list[str]) -> set[str]:
    """The committed paths that actually tripped a risk pattern — what a record must account for."""
    out: set[str] = set()
    for _pat, rx in compile_patterns(patterns):
        out |= {f for f in files if rx.search(f)}
    return out


#: Default floor for a detector's real-input denominator when the project declares detector paths
#: but no `detector_floor`. 1 rather than 0 deliberately: 0 would make the whole check vacuous,
#: which is the defect it exists to close.
DEFAULT_DETECTOR_FLOOR = 1


def _detector_files(files: set[str], detector_paths: list[str]) -> set[str]:
    """Changed files that live under a declared DETECTOR path.

    WHY THIS EXISTS (the enforcement-not-prose design note recurrence, the maintainer 2026-08-01). Definition-of-Done item 10 says an
    acceptance case must use input the builder did not author. It binds whenever the artefact
    JUDGES something — and for a detector over natural input, "used a real corpus" is satisfiable
    by a corpus of size ZERO. Measured the day this was written: this repo's own
    scripts/prompt-guard/real_shapes_test.py evaluated 0 real credentials and exited 0, while
    being named in .claude/qas-verify.json as validation evidence.

    So a commit touching detector code must carry a real-input DENOMINATOR in its verification
    record. The check lives HERE, in the shared record validator, rather than in scripts/qas/
    verify.py, because verify.py has no automatic trigger: it runs when the seat chooses to run
    it. The commit gate is a live hook. the enforcement-not-prose design note's whole finding is that a control which must be
    invited is not a boundary — putting the teeth in the invited half would have reproduced the
    2026-07-23 failure at the same spot, on the same detector.

    MATCHING IS PREFIX-BASED, not regex, and that is deliberate: `detector_paths` is a list of
    repo-relative paths a human maintains, and a mistyped regex fails OPEN (matches nothing)
    while a mistyped path is visible in the config. A trailing "/" means the directory
    recursively; anything else must match the path exactly.
    """
    hits: set[str] = set()
    for d in detector_paths:
        if not isinstance(d, str) or not d.strip():
            continue
        d = d.strip().lstrip("./")
        for f in files:
            if (f == d) or (d.endswith("/") and f.startswith(d)):
                hits.add(f)
    return hits


def _detector_config(cfg: dict | None) -> tuple[list[str], int]:
    """(detector_paths, detector_floor) from a project's gate config, defensively.

    ONE declaration, two readers: this gate and scripts/qas/verify.py's D10 both call this, so the
    detector list is never a second hand-maintained copy. That is the disease ADR 0011 exists to
    cure, and it has already bitten this repo once (the evaluator set vs the settings.json ask
    rules), so a new pair of lists is not created here.

    A floor of 0 is ALLOWED and means "declared, not enforced": the record must still carry a
    command, a source and a denominator, so the number is always stated even where the project has
    decided not to hold it to a minimum. Silence is what this whole mechanism is against; a visible
    0 in a config file is not silence. A missing/garbage floor falls back to the default rather
    than to 0 — an unreadable knob must not quietly disable the check.
    """
    if not isinstance(cfg, dict):
        return [], DEFAULT_DETECTOR_FLOOR
    paths = cfg.get("detector_paths")
    paths = [p for p in paths if isinstance(p, str)] if isinstance(paths, list) else []
    raw = cfg.get("detector_floor", DEFAULT_DETECTOR_FLOOR)
    try:
        floor = int(raw)
    except (TypeError, ValueError):
        floor = DEFAULT_DETECTOR_FLOOR
    return paths, max(floor, 0)


class ChangeRisk(NamedTuple):
    """What one change set is answerable for: the triggers it hit and what a record must NAME.

    ONE RESOLUTION, EVERY BOUNDARY (round-5 H2, ruled by the maintainer, 2026-08-04). Three gates used to
    compute this inline — verification_gate.main(), commit_gate.evaluate(), push_gate's per-commit
    loop — and each computed a slightly different subset. Round 4 found push_gate omitting the
    failure-class view; round 5 found it omitting `detector_hits`, which meant D10's real-input
    denominator was unenforced on exactly the commit paths push_gate exists to backstop. The
    parallel-edit fix was tried on the first and did not prevent the second, so the rule for this
    round is one function all callers share (away-queue rank 41).

    Fields:
      matched        — the risk-pattern strings that fired, plus the literal "detector_paths" when
                       a declared detector is the only trigger. Log/display only.
      risky          — the paths the record must NAME (risk-pattern hits ∪ detector hits).
      detector_hits  — the subset that are declared detectors. EMPTY IS A REAL ANSWER ("this diff
                       touches no detector"), never a request to skip the check — see SkipCheck.
      detector_floor — the project's real-input floor for those detectors.
    """

    matched: list[str]
    risky: set[str]
    detector_hits: set[str]
    detector_floor: int

    @property
    def triggered(self) -> bool:
        """True when this change set needs a binding record at all."""
        return bool(self.matched)


def resolve_risk(files: set[str], cfg: dict | None, *,
                 patterns: list[str] | None = None) -> ChangeRisk:
    """The single risk-and-detector resolution every boundary uses. See ChangeRisk.

    `cfg` is the gate config (.claude/harness-gates.json) — it is what declares `detector_paths`
    and `detector_floor`, so it must be the GATE's config even when the caller's own risk patterns
    come from somewhere else. `patterns` exists for exactly that caller: scripts/qas/verify.py
    reads its pattern list from .claude/qas-verify.json while reading detectors from the gate
    config. Absent, the patterns come from the gate config, falling back to _DEFAULT_PATTERNS.

    A DECLARED DETECTOR IS A TRIGGER IN ITS OWN RIGHT. In this repo scripts/secret-scan.sh and
    publish/ match no risk pattern, so a boundary that exited early on "no pattern matched" would
    leave a declared detector with no enforcement at all — a config that reads like coverage and
    is not. That is why the detector resolution happens here rather than after each caller's
    early exit.
    """
    # WIDEN, never replace: a project adds to the built-in floor, it does not opt out of it.
    pats = patterns if patterns is not None else effective_patterns(cfg)
    matched = _risk_matches(files, pats)
    det_paths, det_floor = _detector_config(cfg)
    det_hits = _detector_files(files, det_paths)
    if det_hits and not matched:
        matched = ["detector_paths"]
    return ChangeRisk(matched, _risk_files(files, pats) | det_hits, det_hits, det_floor)


class SkipCheck(str):
    """An EXPLICIT, REASONED refusal to run one of the conditional record checks.

    WHY A SENTINEL AND NOT `None` (round-5 council, unanimous across four lenses, 2026-08-04).
    `_one_record_problems` used to take `detector_hits=None` and `classes=None`, each meaning
    "skip this check". Both rotted, in consecutive review rounds, at the same call site: round 4
    found push_gate omitting `classes`, round 5 found it omitting `detector_hits` — one slot over
    in the same parameter list. `learning_adopted`, the one parameter Python FORCES a caller to
    supply, has never drifted. The natural experiment was sitting in the file.

    So the permissive defaults are gone: both are required keyword arguments, and a caller that
    genuinely means "skip" must say so in writing. The reason string is carried into
    RecordVerdict.skipped, which the gates print and log — a switched-off check now looks
    different from a check that ran and found nothing, which is the whole disease (every round-5
    finding pointed toward green).

    Subclasses `str` so the reason is greppable in a log line and printable without unwrapping.
    """

    __slots__ = ()


class RecordVerdict(NamedTuple):
    """The judgement on ONE record: why it does not bind, and which checks were switched off.

    `problems` empty = the record binds. `skipped` names any check a caller explicitly declined
    (see SkipCheck) and is NEVER silently dropped: a gate that passed a record with the detector
    check disabled must say so in its reason string, or its log line is byte-identical to a
    genuine pass.

    __bool__ deliberately mirrors the old `list[str]` return, so `if not verdict:` still reads as
    "nothing wrong". That is not cosmetic — it is what makes a call site missed during this
    refactor fail toward BLOCKING rather than toward passing.
    """

    problems: list[str]
    skipped: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.problems)

    def note(self) -> str:
        """Disclosure fragment for a log/reason line — "" when every check actually ran."""
        return "".join(f" [CHECK SKIPPED: {s}]" for s in self.skipped)


#: Minimum size of an `expectation`, in PRINTABLE NON-WHITESPACE characters. Mirrored by
#: scripts/learning/loop.py, which imports this constant rather than repeating the number — the
#: gate demanding a prediction and the store keeping it must agree, or a prediction vanishes in the
#: seam between the two.
EXPECTATION_MIN_CHARS = 12


def expectation_chars(text: str) -> int:
    """How long an `expectation` counts as — printable, non-whitespace characters only.

    WHY NOT `len(text.strip())` (independent review 2026-08-03, L1): twelve U+200B ZERO WIDTH
    SPACE characters satisfied the floor at BOTH the gate and the store's SQLite CHECK, so the
    mandatory prediction field was dischargeable with a string that renders as nothing at all.
    `str.strip()` only removes ASCII/Unicode whitespace at the ENDS and does not consider U+200B
    whitespace in the first place.

    The rule is unicode-general rather than a blocklist of the one character that was found:
    everything in category Z* (separators) and C* (control, format, surrogate, private-use,
    unassigned) is subtracted. That covers U+200B/U+FEFF (Cf), U+00A0 and U+2000-200A (Zs),
    U+2028/U+2029 (Zl/Zp) and every future sibling, instead of the next lookalike reopening it.

    Non-str input counts as 0 — a caller must not have to type-check before asking.
    """
    if not isinstance(text, str):
        return 0
    return sum(1 for ch in text if unicodedata.category(ch)[0] not in ("Z", "C"))


#: Record keys whose value is FREE PROSE ABOUT THE CHANGE rather than a claim about which files it
#: touched, and which therefore may never discharge the coverage bind. One tuple, so the next
#: prose field is added HERE and cannot be forgotten at one of the two consumers (scripts/qas/
#: verify.py imports _coverage_blob rather than re-spelling the list).
_NON_COVERAGE_KEYS = ("failure_class", "expectation")


def _coverage_blob(rec: dict) -> str:
    """The record text that is allowed to COUNT as naming a file, for the coverage checks below.

    It is the whole record MINUS every key in _NON_COVERAGE_KEYS and MINUS every `//`-prefixed
    doc-comment key.

    WHY `failure_class` is subtracted (found while adding that field 2026-08-01, before it
    shipped): coverage is a substring test over the record, and `{"new": "<class sentence>"}` is
    free prose written by the same author. A sentence that happens to say "commit_gate.py returns
    pass when …" would satisfy the requirement to NAME commit_gate.py — so a field added to force a
    write to the learning store would have quietly widened the anti-rubber-stamp rule, which is the
    one rule making a record non-transferable. Naming the files you touched and naming the failure
    class you fixed are two different claims; only the first may discharge coverage.

    WHY `expectation` JOINED IT (independent review 2026-08-03, M2). `expectation` is the same
    shape — mandatory free prose the author writes about the change — and it was added AFTER
    `failure_class` was stripped, so the anti-rubber-stamp bind became dischargeable by the
    prediction sentence alone: "commit_gate.py will keep blocking unvouched risk commits" named
    the file without the record ever claiming to have touched it. Fixed for one field, missed for
    its twin, one round later. That is why the list is a named constant now and not two literals
    in a comprehension.

    WHY `//` KEYS ARE SUBTRACTED TOO (independent review 2026-08-01, F-5). The example record ships
    a `//failure_class` doc comment naming docs/harness/failure-classes.json, and every contributor
    who copies the example carries it. A doc comment is documentation ABOUT the format, not a claim
    about THIS diff, so it must never discharge coverage for a file it happens to mention. Latent
    while the registry is not a risk pattern, and live the moment away-queue rank 25 makes it one —
    i.e. the fix for one finding arms this one. Subtracting the whole `//` convention rather than
    that single key means the next comment added does not reopen it.

    Keep in sync with scripts/qas/verify.py, which imports this function rather than reimplementing
    it — a second copy of this rule is FC-011 with extra steps.
    """
    return json.dumps({k: v for k, v in rec.items()
                       if k not in _NON_COVERAGE_KEYS and not k.startswith("//")},
                      ensure_ascii=False)


def _detector_problems(rec: dict, detector_hits: set[str], floor: int) -> list[str]:
    """Why a record fails to carry a usable real-input denominator. Empty list = it does.

    Shape required in the record:
        "real_input": {"command": "...", "denominator": <int>, "source": "..."}

    `denominator` is the count of externally-sourced items the run actually evaluated — NOT the
    number of test cases, and NOT the corpus size on disk. `command` is what produced it, so the
    number is reproducible rather than asserted. `source` says where the inputs came from, which
    is the part that distinguishes a real corpus from a generated one.

    GOTCHA: bools are ints in Python, so `"denominator": true` would otherwise sail through as 1.
    """
    if not detector_hits:
        return []
    ri = rec.get("real_input")
    if not isinstance(ri, dict):
        return ['detector code changed but the record has no "real_input" object '
                '(needs {"command", "denominator", "source"})']

    why: list[str] = []
    if not isinstance(ri.get("command"), str) or not ri["command"].strip():
        why.append('"real_input.command" is missing — name the command that produced the count')
    if not isinstance(ri.get("source"), str) or not ri["source"].strip():
        why.append('"real_input.source" is missing — say where the inputs came from, and who '
                   'authored them (the point is that the builder did not)')

    den = ri.get("denominator")
    if isinstance(den, bool) or not isinstance(den, int):
        why.append('"real_input.denominator" must be an integer count of real items evaluated')
    elif den < floor:
        why.append(f'"real_input.denominator" is {den}, below the floor of {floor} — a run that '
                   f'evaluated {den} real item(s) did not measure anything. Raise the corpus or '
                   f'lower detector_floor deliberately and say why here')

    # The record must NAME the detector files, on the same anti-rubber-stamp terms as risk paths:
    # a denominator that does not say WHICH detector it measured is transferable between diffs.
    blob = _coverage_blob(rec)
    unnamed = sorted(f for f in detector_hits if f not in blob and Path(f).name not in blob)
    if unnamed:
        shown = ", ".join(unnamed[:4]) + (f" (+{len(unnamed) - 4} more)" if len(unnamed) > 4 else "")
        why.append(f"does not mention the detector file(s) it claims to have measured: {shown}")
    return why


#: The failure-class registry (ADR 0014). One constant, two readers (this module and commit_gate),
#: for the same reason _detector_config exists: a second hand-maintained copy of a path is the
#: drift FC-011 describes. Deliberately NOT a config key — the registry file IS the declaration,
#: so there is no knob that can be set to a value the file contradicts, and a project that never
#: adopted ADR 0014 needs no line anywhere to decline this (see _failure_class_problems).
FAILURE_CLASSES_REL = "docs/harness/failure-classes.json"

#: Registry ids are exactly FC-### — the same shape check_failure_classes() enforces in
#: scripts/check-harness.py. Keep the two in sync: this one decides what a RECORD may cite, that
#: one decides what the registry may contain, and a citation that cannot be an id is a dangling
#: reference (FC-005) rather than a typo the gate should silently repair.
_FC_ID_RE = re.compile(r"FC-\d{3}")


class FailureClassRegistry(NamedTuple):
    """What the gate knows about the failure-class registry AROUND one commit.

    Three fields, because the interesting states are more than present/absent:
      adopted — the project has a registry on at least one side of this commit. False means
                ADR 0014 was never adopted here and the whole check is skipped (house posture,
                same as check_failure_classes() and detector_paths: a mechanism a project has not
                taken up must not manufacture a block it has no way to satisfy).
      known   — the ids the registry holds AFTER this commit; None means the file is there and is
                NOT a readable registry. None is not the same as empty: empty means "no classes
                yet", None means "the store this rule protects is broken."
      added   — ids present after this commit and absent at HEAD, i.e. what this commit WRITES.
                None means undeterminable (one of the two snapshots is unreadable), which must
                never read as "nothing was added" — that would make an unreadable HEAD copy an
                easy way to pass a {"new": ...} claim with no entry at all.
    """

    adopted: bool
    known: frozenset[str] | None
    added: frozenset[str] | None


#: What `_git_blob` returns when the path IS at the ref (or its state could not be determined) but
#: usable text could not be obtained. Deliberately not valid JSON, so `_registry_ids` reports None
#: and the registry reads as PRESENT-BUT-UNREADABLE — which blocks citations and {"new": ...} while
#: still allowing "none". Any non-JSON string would do; a named constant makes the intent greppable.
UNREADABLE_BLOB = "\x00<registry bytes could not be read>"


def _git_blob(root: Path, ref: str) -> str | None:
    """One path's content at a git ref (`HEAD:p`, `:p` for the index), or None if it is not there.

    THREE answers, and callers depend on all three:
      * None                — the path does not exist at that ref (never adopted, or deleted by
                              this commit). ONLY a non-zero `git show` means this.
      * ""                  — the path exists and holds nothing (a truncated registry — broken).
      * UNREADABLE_BLOB     — the path is there but its bytes are not usable text, or git could not
                              be asked at all.

    WHY THE THIRD ONE EXISTS (independent review 2026-08-01, F-1 — reproduced before it shipped).
    This used to decode with `text=True` and funnel every exception into `None`. A registry that is
    not valid UTF-8 made `git show` exit 0 while Python raised UnicodeDecodeError, so BOTH the index
    and HEAD snapshots read as "absent", `adopted` went False, and the entire failure_class
    requirement silently switched off — logging an ordinary `pass`, byte-identical to a genuine one.
    That is this repo's own registered class: the publication tripwire that SKIPPED non-UTF8 files so
    ten .pyc build paths read as CLEAN (.claude/harness-gates.json cites it). A detector that cannot
    fire renders exactly like a clean result, so decoding is lossy-but-total and "I could not read
    it" is never spelled the same way as "it is not there".
    """
    try:
        r = subprocess.run(["git", "-C", str(root), "show", ref],
                           capture_output=True, timeout=8)
    except Exception:
        # Git could not be asked (timeout, OS error). We do NOT know that the path is absent, and
        # guessing "absent" is the one guess that disables the check. Fail toward measuring.
        return UNREADABLE_BLOB
    if r.returncode != 0:
        return None
    try:
        return r.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return UNREADABLE_BLOB


def _registry_ids(blob: str) -> frozenset[str] | None:
    """The `entries[].id` set in one snapshot of the registry; None if these bytes are not one.

    Strict on shape (a dict with an `entries` list) and lenient inside it (an entry without a
    string id is skipped, not fatal) — validating individual entries is check_failure_classes()'s
    job in scripts/check-harness.py, and duplicating it here would be a second opinion that can
    disagree with the first.
    """
    try:
        data = json.loads(blob)
    except Exception:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        return None
    return frozenset(e["id"] for e in data["entries"]
                     if isinstance(e, dict) and isinstance(e.get("id"), str))


def _failure_class_registry(post: str | None, head: str | None) -> FailureClassRegistry:
    """Build the registry view from the two snapshots: after this commit, and at HEAD."""
    if post is None and head is None:
        return FailureClassRegistry(False, None, None)
    # A registry DELETED by this commit leaves no ids behind — so a citation cannot resolve and a
    # {"new": ...} claim cannot land. The commit that removes the registry does not get to be the
    # one commit exempt from the field it removes.
    known = _registry_ids(post) if post is not None else frozenset()
    head_ids = _registry_ids(head) if head is not None else frozenset()
    added = None if (known is None or head_ids is None) else frozenset(known - head_ids)
    return FailureClassRegistry(True, known, added)


def _registry_from_git(root: Path) -> FailureClassRegistry:
    """Registry view for the commit-msg gate: the INDEX against HEAD.

    THE INDEX, NOT THE WORKTREE — this is the whole load-bearing choice of the "same commit" rule.
    The claim being checked is "a matching entry LANDS in this commit", and only the index says
    what lands. Reading the worktree would accept an entry written to disk and never staged: the
    record would ship pointing at a class the registry does not contain, which is the index/
    worktree inversion commit_gate.staged_records() already closes for records themselves. Under
    partial staging the two genuinely differ, and the index is the one that becomes history.

    `:path` resolves to HEAD's content for a tracked file nobody staged, so one read covers both
    "staged a registry change" and "left the registry alone".
    """
    return _failure_class_registry(_git_blob(root, f":{FAILURE_CLASSES_REL}"),
                                   _git_blob(root, f"HEAD:{FAILURE_CLASSES_REL}"))


def _registry_from_worktree(root: Path) -> FailureClassRegistry:
    """Registry view for the legacy PreToolUse path, which runs BEFORE anything is staged.

    There the worktree is the only available picture of "after this commit" — the same
    approximation that path already makes for records themselves (_record_problems reads them off
    disk). Weaker than _registry_from_git by exactly one bypass (write the entry, don't stage it),
    and that is acceptable only because this path is the transition net for a repo where the real
    commit-msg gate is not installed. Wiring it at all is the point: leaving the fallback unaware
    of the field would make the requirement vanish precisely when the main gate is missing.

    A SYMLINKED registry counts as present-but-unreadable rather than absent (F6 posture): a
    symlink can point outside the repo, and the safe reading of "I cannot trust these bytes" is
    the one that blocks citations, not the one that switches the check off.
    """
    p = root / FAILURE_CLASSES_REL
    try:
        if p.is_symlink():
            post: str | None = ""
        elif p.is_file():
            post = p.read_text(encoding="utf-8", errors="replace")
        else:
            post = None
    except Exception:
        post = ""
    return _failure_class_registry(post, _git_blob(root, f"HEAD:{FAILURE_CLASSES_REL}"))


#: The file whose presence means a project has adopted the learning loop. Same declaration style as
#: the failure-class registry: the FILE is the declaration, so there is no config key to forget and
#: no way to be half-adopted.
LEARNING_LOOP_REL = "scripts/learning/loop.py"


def _learning_adopted(root: Path, ref: str = ":") -> bool:
    """True when this project runs the learning loop at `ref` (default: the index — what LANDS).

    Deliberately asks git rather than the filesystem, for the same reason the registry view does:
    the claim being gated is about the commit being made, and only the index says what that is.
    An unreadable answer counts as ADOPTED — failing toward asking for a prediction is cheap and
    visible, while failing toward silence is the whole disease.
    """
    try:
        r = subprocess.run(["git", "-C", str(root), "cat-file", "-e", f"{ref}{LEARNING_LOOP_REL}"],
                           capture_output=True, timeout=8)
        return r.returncode == 0
    except Exception:
        return True


def _failure_class_problems(rec: dict, reg: FailureClassRegistry | None) -> list[str]:
    """Why a record fails to declare which PROVEN failure class this change belongs to.

    Shape required in the record — exactly three, and OMISSION IS NOT ONE OF THEM:
        "failure_class": "FC-017"                  a RECURRENCE: the check for that class existed
                                                   and did not fire. The sharpest datum we hold.
        "failure_class": {"new": "<sentence>"}     a NEW class, whose entry must land in
                                                   docs/harness/failure-classes.json in THIS commit.
        "failure_class": "none"                    an explicit positive assertion that this change
                                                   fixed no failure of any class.

    WHY THIS EXISTS (a decision by the maintainer, 2026-08-01; recorded internally). MEASURED when it was queued: the registry had not
    changed since 48ac48b (2026-07-30) through the eight commits that followed, at least three of
    which fixed instances of this repo's flagship failure class — none produced an entry. The
    store was fed by discipline alone, and the discipline stopped, exactly as the enforcement-not-prose design note says
    prohibition-shaped rules do. The commit gate is the one surface that already fires without
    being invited, so the write belongs here. `"none"` is accepted and is NOT a loophole: it is a
    claim ON the record, greppable and auditable, which silence never was.

    WHY {"new"} DOES NOT HAVE TO MATCH THE ENTRY'S TEXT. The gate requires that a new entry landed,
    not that the sentence equals its `class` field. Demanding equality would put the same sentence
    in two files with nothing keeping them in sync — FC-011 exactly, and registry entries are long
    and get amended for clarity. Demanding the record name the new ID instead would force the
    author to allocate an id before writing the record, in a file the same commit is editing.
    HONEST RESIDUAL, stated rather than hidden: this proves the WRITE happened, not that the
    sentence describes the entry. The write is the thing that measurably stopped.

    CASE SENSITIVITY IS ASYMMETRIC, on purpose. `"none"` is a KEYWORD and is matched
    case-insensitively — blocking a commit over `"None"` is the annoyance that gets a gate ripped
    out. An FC id is a KEY INTO the registry: `"fc-001"` is rejected (with the correct spelling in
    the message) because a citation that does not match the registry's own spelling breaks the
    derived metric this field exists to produce — recurrence counts per class are computed by
    matching these strings against entry ids.

    Surrounding whitespace is stripped from string values; nothing else is normalised.
    """
    if reg is None or not reg.adopted:
        return []

    legal = ('an existing "FC-NNN", {"new": "<one-sentence class>"} with the entry added to '
             f'{FAILURE_CLASSES_REL} in THIS commit, or "none"')

    if "failure_class" not in rec:
        return ['"failure_class" is missing — say which PROVEN failure class this change belongs '
                f'to: {legal}. Omission is what stopped the learning store growing (rank 30)']

    val = rec["failure_class"]

    if isinstance(val, dict):
        sentence = val.get("new")
        if not isinstance(sentence, str) or not sentence.strip():
            return ['"failure_class" object must be {"new": "<one-sentence class>"} — the '
                    'generalisation, not the incident']
        if reg.added is None:
            return ['"failure_class" claims a NEW class, but the registry could not be read on '
                    f'both sides of this commit ({FAILURE_CLASSES_REL}), so the gate cannot see '
                    'the entry land — repair the registry first']
        if not reg.added:
            return ['"failure_class" claims a NEW class but this commit adds no entry to '
                    f'{FAILURE_CLASSES_REL} — write the entry and STAGE it (the record and the '
                    'entry travel together, or the store is fed by memory again)']
        return []

    if isinstance(val, str):
        s = val.strip()
        if s.lower() == "none":
            return []
        if _FC_ID_RE.fullmatch(s):
            if reg.known is None:
                return [f'"failure_class" cites {s} but {FAILURE_CLASSES_REL} is not a readable '
                        'registry, so the citation cannot be resolved — repair the registry first']
            if s not in reg.known:
                return [f'"failure_class" cites {s}, which is not an entry in '
                        f'{FAILURE_CLASSES_REL} ({len(reg.known)} entries) — cite a real class, '
                        'or declare a new one with {"new": "..."} and add it in this commit']
            return []
        if _FC_ID_RE.fullmatch(s.upper()):
            return [f'"failure_class" is {val!r}; use the registry\'s own spelling {s.upper()} — '
                    'recurrence counts are computed by matching this string against entry ids']
        return [f'"failure_class" is {val!r}, which is neither an FC-NNN id nor "none" — {legal}']

    if val is None:
        return ['"failure_class" is null — null is silence with extra steps. Write the string '
                '"none" if this change fixed no failure of any class']
    return [f'"failure_class" must be a string or an object, got {type(val).__name__} — {legal}']


def is_record_path(path: str, verification_dir: str) -> bool:
    """True when `path` is a candidate VERIFICATION RECORD: under `verification_dir`, ending `.json`.

    THE ONE DEFINITION, and the reason it is public. FOUR boundaries have to answer "is this
    staged/committed file a verification record?" — the pre-tool-use gate (`_record_problems`), the
    commit-msg gate (`commit_gate.staged_records`), the pre-push re-scan
    (`push_gate._range_records`) and the learning harvest (`loop.harvest`). Until 2026-08-05 each
    carried its own copy of the same two-clause test, and round 6's mutant campaign killed NONE of
    them: m0095/m0114 (verification_gate), m0142 (commit_gate) and m0163 (push_gate) each widened a
    copy — `and` → `or`, or the `continue` dropped to `pass` — and every mapped suite stayed green.
    One shape at four sites, unpinned at all four. Callers import this; they must not re-derive it.

    BOTH CLAUSES ARE LOAD-BEARING, and they fail in opposite directions:
      * without the directory clause, ANY staged `.json` becomes evidence — a fixture, a lockfile,
        `package.json` — so a risky commit can vouch for itself with a file it was adding anyway.
        That is the anti-rubber-stamp rule defeated at the door, before binding is ever considered.
      * without the `.json` clause, every file under the verification directory is fed to the record
        reader. Non-JSON is skipped downstream, so no gate misbehaves TODAY — but the four
        boundaries would no longer agree on what a record even is, and a record one boundary
        accepts while another refuses is the round-5 H1 defect class exactly.

    `verification_dir` is the project's configured value (`.claude/harness-gates.json` →
    `verification_dir`). The trailing slash is normalised so `docs/status/verification` and
    `docs/status/verification/` behave identically — and so that a SIBLING whose name merely starts
    with it (`docs/status/verification-archive/r.json`) is refused rather than accepted.

    `path` is repo-relative and slash-separated, exactly as git reports it (`git diff --cached
    --name-only`, `git show --name-only`). This predicate never touches the filesystem, so it is
    equally valid against the index, a commit tree, or the worktree — which is why all four
    boundaries can share it despite reading from three different places.
    """
    vdir = verification_dir.rstrip("/") + "/"
    return path.startswith(vdir) and path.endswith(".json")


def _record_problems(root: Path, files: set[str], risky: set[str],
                     verification_dir: str, max_age_days: int,
                     *,
                     detector_hits: set[str] | SkipCheck,
                     detector_floor: int,
                     classes: FailureClassRegistry | SkipCheck) -> list[str]:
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
      4. LEARNING — `failure_class` says which proven class this change belongs to (or "none").
                   `classes` carries the registry view it is judged against, and it is a REQUIRED
                   keyword argument. It used to default to None, which meant "skip", and that
                   default is what push_gate silently inherited: the field was unenforced on
                   exactly the commit paths push_gate exists to backstop (independent review
                   2026-08-01, F1, reproduced by cherry-pick and by --amend). Its twin,
                   `detector_hits`, rotted the same way one round later (2026-08-03, H2). Both are
                   required now, and a caller that genuinely must skip passes SkipCheck("<reason>")
                   — which comes back in RecordVerdict.skipped and is printed, never absorbed.

    Honest residual: this proves the record DESCRIBES this diff, not that the described checks were
    truly run. That last step can't be settled from inside the committing process — it needs an
    independent record of the check's execution. Overclaiming here would recreate the very problem.
    """
    vdir = verification_dir.rstrip("/") + "/"          # for the message below; the FILTER is shared
    candidates: list[tuple[str, dict]] = []
    for f in sorted(files):
        if not is_record_path(f, verification_dir):    # one definition, four call sites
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
        verdict = _one_record_problems(rec, risky, max_age_days,
                                       learning_adopted=_learning_adopted(root),
                                       detector_hits=detector_hits, detector_floor=detector_floor,
                                       classes=classes)
        if not verdict.problems:
            return []  # one fully-binding record is enough
        problems.append(f"{name}: " + "; ".join(verdict.problems))
    return problems


def _one_record_problems(rec: dict, risky: set[str], max_age_days: int,
                         *,
                         learning_adopted: bool,
                         detector_hits: set[str] | SkipCheck,
                         classes: FailureClassRegistry | SkipCheck,
                         asof: date | None = None,
                         detector_floor: int = DEFAULT_DETECTOR_FLOOR) -> RecordVerdict:
    """The specific ways a single record fails to bind. See _record_problems for the rationale.

    THE FOUR KEYWORD ARGUMENTS ARE NOT SYMMETRIC, and the asymmetry is the round-5 fix:
      * `learning_adopted`, `detector_hits`, `classes` are REQUIRED. Each one governs a check, and
        a default that means "check less" is the defect this parameter list produced twice in
        consecutive review rounds (see the LEARNING paragraph in _record_problems). A fifth
        consumer written later now fails at the call, not silently at runtime.
      * `asof` defaults to None meaning TODAY — that is "now", not "skip", and it changes which
        day freshness is measured from, never whether it is measured.
      * `detector_floor` keeps a value default because a missing floor falls back toward MEASURING
        (DEFAULT_DETECTOR_FLOOR = 1), not toward silence.
    To decline a check deliberately, pass SkipCheck("why") — the reason is returned in
    RecordVerdict.skipped so the caller can print it. Passing None raises TypeError: an unknown
    state must render red, not green.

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
    if detector_hits is None or classes is None:
        raise TypeError(
            "_one_record_problems: detector_hits and classes are REQUIRED and may not be None. "
            "Pass the real value, or SkipCheck('why this check cannot run here') — a default that "
            "means 'check less' is what produced the round-4 and round-5 blocking findings.")
    skipped: list[str] = []
    why: list[str] = []

    if not isinstance(rec.get("diff"), str) or not rec["diff"].strip():
        why.append('"diff" is missing or empty')
    checks = rec.get("checks")
    if not isinstance(checks, list) or not [c for c in checks if isinstance(c, str) and c.strip()]:
        why.append('"checks" must be a non-empty list of statements')
    if not isinstance(rec.get("evidence"), str) or not rec["evidence"].strip():
        why.append('"evidence" is missing or empty — name the command(s) you actually ran')

    # LEARNING LOOP — ENFORCED (the maintainer switched it on 2026-08-02; away-queue ranks 36/38).
    #
    # A risk-triggering record must say what it PREDICTS will be true if the change is right. A log
    # of decisions can always be narrated afterwards into "that went fine"; a log of predictions
    # cannot, and that asymmetry is the entire reason the field exists. The prediction is what lets
    # the record contradict its own author later, via scripts/learning/loop.py.
    #
    # ADOPTION IS THE FILE, exactly as it is for failure_class: a project without
    # scripts/learning/loop.py has not adopted the loop and is not gated by this. There is no config
    # key to forget, and no way to be half-adopted.
    #
    # The floor MIRRORS scripts/learning/loop.py, which IMPORTS EXPECTATION_MIN_CHARS and
    # expectation_chars from this module rather than repeating them. They must agree: a record this
    # gate accepted but the store refused would be a prediction that vanished between being demanded
    # and being kept — the seam is the failure, so there is now exactly one number and one counter.
    # Counting is printable-non-whitespace (see expectation_chars): twelve U+200B characters used to
    # clear the floor at both ends (independent review 2026-08-03, L1).
    # Honest residual: no check can enforce FALSIFIABLE. "expect: it works" clears the floor and
    # says nothing. What catches that is watch.py's never-resolved percentage, not this line.
    if learning_adopted:
        exp = rec.get("expectation")
        if exp is None:
            why.append('"expectation" is missing — write what you predict will be TRUE if this '
                       'change is right, in a form that could later be observed to be FALSE '
                       '(scripts/harness-gates/README.md). A decision with no prediction cannot '
                       'be wrong in the record, only in the world')
        elif not isinstance(exp, str) or expectation_chars(exp) < EXPECTATION_MIN_CHARS:
            why.append(f'"expectation" says nothing — it must be a sentence that could be observed '
                       f'to be FALSE, not a placeholder (needs {EXPECTATION_MIN_CHARS}+ printable '
                       f'non-whitespace characters; this has {expectation_chars(exp)})')

    # COVERAGE: the record must name every path that tripped a trigger. Basename counts, so a
    # record may refer to "rule_owners_test.py" without repeating the full path every time.
    # The `failure_class` sentence is excluded from the text that counts — see _coverage_blob.
    blob = _coverage_blob(rec)
    unnamed = sorted(f for f in risky if f not in blob and Path(f).name not in blob)
    if unnamed:
        shown = ", ".join(unnamed[:4]) + (f" (+{len(unnamed) - 4} more)" if len(unnamed) > 4 else "")
        why.append(f"does not mention the risk-triggering file(s): {shown}")

    # FRESHNESS: an old record cannot vouch for new work — and it may never claim a day that has
    # not happened. TWO INDEPENDENT `if`s, not an if/elif chain (round-5 H1): the predicate is
    # `0 <= age_today` AND `age_asof <= max_age_days`, and chaining them meant whichever fired
    # first hid the other. scripts/qas/verify.py used to carry its own private version of this and
    # got the sign wrong — `today - future_date <= max_age` is negative, so a record dated
    # 2099-01-01 was fresh forever. It now calls this function; there is one predicate again.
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
            if rec_date > date.today():  # fraud — a day that has not happened yet, vs TODAY only
                why.append(f'"date" is in the future: {raw}')

    # THE FORCED WRITE TO THE LEARNING STORE (rank 30). Structural, so it sits with the other
    # shape rules rather than after the two conditional ones. A SkipCheck here is DISCLOSED, not
    # absorbed: push_gate declines it for commits authored before the rule existed, and says so.
    if isinstance(classes, SkipCheck):
        skipped.append(f"failure_class — {classes}")
    else:
        why.extend(_failure_class_problems(rec, classes))

    # DETECTOR DENOMINATOR (containment is architectural, not prompting). Appended last so the cheap structural problems
    # are reported first; see _detector_problems for why this lives in the gate and not in verify.py.
    # An EMPTY set is a real answer ("this diff touches no declared detector") and runs the check;
    # only SkipCheck declines it.
    if isinstance(detector_hits, SkipCheck):
        skipped.append(f"detector real-input — {detector_hits}")
    else:
        why.extend(_detector_problems(rec, detector_hits, detector_floor))
    return RecordVerdict(why, tuple(skipped))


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
    # scripts/qas/ holds the done-verifier (verify.py) and the suite runner. Leaving it out meant
    # the Definition-of-Done verifier did not treat changes to ITSELF as risk-triggering, so it
    # could be edited without the commit gate demanding a binding verification record — the same
    # shape as the git-hooks/ omission above, found 2026-08-01 by a council lens and confirmed.
    # scripts/learning/ holds the loop whose PRESENCE is what switches the expectation requirement
    # on. Leaving it out meant one unrecorded `git rm` retired the requirement for every future
    # commit, logging an ordinary "pass" — the same shape as the git-hooks/ and scripts/qas/
    # omissions above, found the same way (independent review 2026-08-02, F1). Measured before
    # adding: 0 of the last 50 commits touch it, so this costs nothing on routine work.
    r"(^|/)scripts/(prompt-guard|harness-gates|git-hooks|qas|learning)/",
    # ── FOUR MORE EVALUATOR PATHS, ruled 2026-08-05 by the maintainer (away-queue rank 26) ───────
    # ADR 0011 declares 13 evaluator paths; MEASURED 2026-08-01, seven of them were not risk-
    # triggering here, so the files that JUDGE this repo's work could be edited without the commit
    # gate ever demanding a binding verification record. Two of the seven (scripts/qas/verify.py
    # and verify_test.py) were closed by the `qas` alternative above. These are the remaining four.
    #
    #   harness-evals/            the replay runner — it is what re-proves a failure class still
    #                             has teeth, so a defect here makes stale teeth look live.
    #   rule-owners.json          the rule registry AND the canonical evaluator_set itself. The
    #                             tripwire reads its `paths` list; editing it ungated is how the
    #                             watch list shrinks quietly (the M4 hole, one layer up).
    #   failure-classes.json      the spine. Flipping `teeth` to null was the council's named
    #                             cheapest attack on the whole program.
    #   secret-scan.sh            a gate component pre-push runs, and a detector over natural
    #                             input.
    #
    # MEASURED COST BEFORE ADDING (replayed over the last 93 commits, 2026-08-05): these four
    # patterns newly gate 6 commits — 6.5%. The set as a whole goes from firing on 41 of 93 (44.1%)
    # to 47 (50.5%), because most commits that touch these files already touch a gated path too.
    # SEPARATE FINDING, not this change's to fix: a 44% pre-existing fire rate is far above the
    # 17.9% another project measured and called "a control that fires on routine work gets switched
    # off" (2026-08-02 mailbox). That is a values question and it goes to the maintainer.
    #
    # WHY scripts/check-harness.py IS DELIBERATELY NOT HERE — the maintainer's ruling, and the number
    # is the argument. It is touched by 23 of the last 93 commits (~25%; his ruling cited 22 of 93,
    # re-measured today), and a gate that fires on a quarter of all commits is one people learn to
    # route around; the override tag then degrades from a deliberate act into a reflex, which costs
    # more protection than this pattern would buy. It
    # stays covered by ADR 0011's tripwire and by its Edit/Write ask-rules, neither of which has a
    # per-commit friction cost. Revisit only if check-harness.py is ever edited carelessly.
    # NOTE, and it is why rank 26's own proposal was not implemented as written: rank 26 also
    # suggested a check asserting evaluator_set is a strict SUBSET of these patterns. That check is
    # incompatible with the ruling above — it would fail permanently on check-harness.py by design.
    # A control that can only be satisfied by undoing a decision is not a control.
    r"(^|/)scripts/harness-evals/", r"(^|/)scripts/secret-scan\.sh$",
    r"(^|/)docs/harness/(rule-owners|failure-classes)\.json$",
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
    patterns = effective_patterns(cfg)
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

        # ONE risk-and-detector resolution, shared with commit_gate and push_gate (see
        # resolve_risk). A declared detector path is a trigger in its own right, which is why the
        # early exit below tests the resolved `matched` rather than the pattern hits alone.
        risk = resolve_risk(files, cfg, patterns=patterns)
        matched = risk.matched
        if not matched:
            _log(root, "pass", f"clean {len(files)}f")
            sys.exit(0)  # the common case: not risk-triggering -> silent

        risky = risk.risky
        record_why = _record_problems(root, files, risky, verification_dir, max_record_age,
                                      detector_hits=risk.detector_hits,
                                      detector_floor=risk.detector_floor,
                                      classes=_registry_from_worktree(root))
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
            '      "failure_class" (an FC-NNN id, {"new": "..."} added to the registry in this\n'
            '      commit, or "none"), "expectation" (what you predict will be TRUE if this change\n'
            "      is right — required wherever scripts/learning/loop.py exists), and it must NAME\n"
            "      each risk-triggering file above — a record that doesn't name them could belong\n"
            "      to any commit, which is a rubber stamp. NOTE: neither \"failure_class\" nor\n"
            '      "expectation" counts as naming a file; say it in "diff" or "files".\n'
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
