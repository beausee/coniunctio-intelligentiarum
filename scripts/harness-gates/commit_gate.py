#!/usr/bin/env python3
"""
commit_gate.py — the verification gate, at the real commit boundary.

WHAT CHANGED AND WHY (the maintainer's call, 2026-07-25, on a cross-project audit)
    The previous gate ran as a Claude Code `PreToolUse` hook and inferred what a commit would do
    by PARSING THE BASH COMMAND STRING. An audit found ~10 distinct bypasses over four rounds — and
    the diagnostic was that rounds 2 and 3 were each caused by the previous round's fix. Correctly
    parsing shell (aliases, `cd`, `-C`, heredocs, here-strings, line continuations, nested
    `bash -c`, several commands per call) is not a winnable target for a stdlib tokenizer. Every
    fix that scoped one scan left the others unscoped.

    This module does not parse anything. Git tells us the staged set directly. That does not FIX
    the bypass class — it DELETES it: alias resolution, quote-splitting, variable-splitting, `cd`,
    `-C`, heredocs, multi-command lines, `-a` special-casing and pathspec parsing all became
    unnecessary rather than merely handled.

WHY `commit-msg` AND NOT `pre-commit`
    The `[gate-ok: reason]` override lives in the COMMIT MESSAGE, and `pre-commit` never receives
    the message. `commit-msg` is the only hook that gets both inputs: the message file as argv[1],
    and the staged set via `git diff --cached`. Choosing `pre-commit` would silently drop the
    override — the one escape hatch a human needs when the gate is wrong.

WHAT IS DELIBERATELY UNCHANGED
    The anti-rubber-stamp record binding (closed 2026-07-25) is reused verbatim from
    verification_gate.py: a record must NAME every risk-triggering path, carry non-empty evidence,
    and be dated within the freshness window. That logic was hard-won and is independent of where
    the gate fires; only the trigger moved.

ONE STRUCTURAL FIX THAT COMES FREE
    Records are read from the INDEX (`git show :<path>`), never the worktree. An audit finding was
    that validating the worktree while committing the index lets you stage a garbage record, repair
    it on disk, and have the gate pass while the empty one lands — which inverts the enforcement-not-prose design note's "the
    artifact IS the evidence" premise. Reading the index makes that inversion unrepresentable.

THREAT MODEL, STATED HONESTLY
    `--no-verify` skips this hook. That is an explicit, typed, visible act — the same shape as the
    `[gate-ok: reason]` override the gate already accepts. The enforcement research measured DECAY (a seat forgetting
    deep in a session), not deliberate evasion. Against decay this is strictly better than the old
    design, because it cannot be missed by how a command happens to be phrased. Against a seat
    determined to evade its own gate, neither design holds — and the old one only appeared to.

EXIT CODES
    0 = allow the commit · 1 = block it (git aborts the commit and prints stderr)
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# Reuse the record-binding logic rather than reimplementing it — two copies of this rule would be
# exactly the drift the rule-owner registry exists to prevent.
from verification_gate import (  # noqa: E402
    CONFIG_REL, V_BLOCKED, V_DISABLED, V_ERROR, V_FAIL_OPEN, V_OVERRIDE, V_PASS,
    _DEFAULT_PATTERNS, _load_config, _log, _one_record_problems, _risk_files,
    _risk_matches,
)

#: Reason string used when the commit under inspection is the one turning the gate OFF. A forced
#: risk trigger rather than a pattern match: whether the config path happens to match this
#: project's risk_patterns is luck, and the gate's own disablement must not depend on luck.
DISABLE_TRIGGER = "this commit removes or disables the gate config"

# Keep in sync with verification_gate's default: 3 days, short by design — evidence is written FOR
# a change, so an old record describes different work. Widen via record_max_age_days in
# .claude/harness-gates.json when a review legitimately spans days. (The two gates disagreeing on
# freshness was caught by the 2026-07-26 publication audit; one constant, one truth.)
DEFAULT_MAX_AGE_DAYS = 3


def _message_override(message: str, tag_re: str) -> bool:
    """True if the FINAL commit message carries the override tag.

    verification_gate's version of this tokenized a bash command to dig the value out of `-m`.
    Here the message is handed to us directly, so that whole step disappears — one more piece of
    parsing deleted rather than fixed.

    Two things git does that matter:
      * lines starting with `#` are stripped from the final message, so a tag sitting in a comment
        would NOT be in the committed message — honouring it would let a comment silently disable
        the gate;
      * everything after a `# ------------------------ >8 ------------------------` scissors line
        is discarded by `--verbose`/`--cleanup=scissors`.
    We strip both before matching, so the gate reads exactly what will be recorded in history.
    """
    lines: list[str] = []
    for line in message.splitlines():
        if line.startswith("# ------------------------ >8"):
            break
        if line.startswith("#"):
            continue
        lines.append(line)
    try:
        return re.search(tag_re, "\n".join(lines), re.IGNORECASE) is not None
    except re.error:
        return False


def _git(root: Path, *args: str) -> str:
    """Run a git command in `root` and return stdout ('' on failure — callers decide severity)."""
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


def staged_files(root: Path) -> set[str]:
    """Every path this commit touches, from git itself — INCLUDING deletions.

    This is the whole of what the old gate tried to infer from the command string, and unlike
    that inference it is authoritative: it already accounts for `git commit -a`,
    `git commit <pathspec>`, amends, and anything else that alters the index, because those all
    update the index BEFORE hooks run.

    DELETIONS WERE EXEMPT UNTIL 2026-07-27 (`--diff-filter=ACMR`, on the theory that "a deleted
    file cannot carry a risk") and the premise is backwards: deleting an access-control file, a
    hook, or the gate config IS the risky edit. A delete-only commit produced an EMPTY set here,
    so the gate reported "nothing staged" and passed — an inert gate wearing a pass, the exact
    failure the enforcement-not-prose design exists to prevent. Found in the orchestration
    project's copy 2026-07-26, confirmed live here. A deletion that trips no risk pattern is
    still free.
    """
    out = _git(root, "diff", "--cached", "--name-only")
    return {line.strip() for line in out.splitlines() if line.strip()}


def staged_records(root: Path, files: set[str], verification_dir: str) -> list[tuple[str, dict]]:
    """(path, record) for every verification record IN THE INDEX — never the worktree.

    Reading via `git show :<path>` is the structural fix for the index/worktree inversion: the
    bytes validated here are byte-for-byte the bytes being committed, so repairing a file on disk
    after staging a broken one cannot buy a pass.
    """
    vdir = verification_dir.rstrip("/") + "/"
    out: list[tuple[str, dict]] = []
    for f in sorted(files):
        if not (f.startswith(vdir) and f.endswith(".json")):
            continue
        blob = _git(root, "show", f":{f}")
        if not blob:
            continue
        try:
            rec = json.loads(blob)
        except Exception:
            continue
        if isinstance(rec, dict):
            out.append((f, rec))
    return out


def _committed_config(root: Path) -> dict | None:
    """The gate config as COMMITTED (HEAD, else the index) — not as it sits on disk.

    See the call site in main() for why. Returns None when the project tracks no config, which is
    the legitimate "never opted in" case; the caller then falls back to the worktree copy so a
    brand-new, not-yet-committed opt-in still works.
    """
    for ref in (f"HEAD:{CONFIG_REL}", f":{CONFIG_REL}"):
        blob = _git(root, "show", ref)
        if blob:
            try:
                cfg = json.loads(blob)
                if isinstance(cfg, dict):
                    return cfg
            except Exception:
                continue
    return None


def _merge_heads(root: Path) -> list[str]:
    """Commit ids being merged in (empty when no merge is in progress).

    `--git-path` resolves correctly in worktrees/submodules, where `.git` is a FILE and a literal
    `root/.git/MERGE_HEAD` test silently reports no-merge (found by audit).
    """
    try:
        out = subprocess.run(["git", "-C", str(root), "rev-parse", "--git-path", "MERGE_HEAD"],
                             text=True, capture_output=True, check=True).stdout.strip()
        p = Path(out)
        mh = p if p.is_absolute() else root / p
    except Exception:
        mh = root / ".git" / "MERGE_HEAD"
    try:
        return [ln.strip() for ln in mh.read_text().splitlines() if ln.strip()]
    except Exception:
        return []


def _merge_delta(root: Path, heads: list[str]) -> tuple[set[str], bool]:
    """(paths staged BEYOND the mechanical merge, reliable?) — the part a human actually authored.

    WHY THIS REPLACED A BLANKET EXEMPTION (the maintainer's call, 2026-07-26, an audit finding).
    Merges were exempted wholesale because a merge's `git diff --cached` is the UNION of every
    change on the branch, so demanding one record naming all of it is paperwork, not evidence —
    each constituent was gated at its own boundary. That reasoning is still right, and it is
    exactly as wide as the mechanical merge result and no wider. It said nothing about content
    STAGED DURING the merge, which is unreviewed by construction: `git merge --no-commit`, edit
    anything (including this gate), `git add`, commit — and the audit landed a neutered
    `commit_gate.py` that had never existed on any branch, under a log line claiming its
    "constituents were gated at their own boundaries". An audit trail that states something false
    is worse than one that says nothing.

    So: reconstruct what the merge WOULD have produced on its own (`git merge-tree`, which writes
    no state and touches no index), and gate the difference between that tree and what is actually
    staged. Conflict resolutions show up here too — correctly: a resolution is authored content,
    and it is precisely where a risk file gets quietly edited.

    Returns `reliable=False` when the mechanical result cannot be computed (ancient git, octopus
    merge, an unreadable tree). Callers must then fall back to gating the whole staged set: the
    honest failure of a merge-aware gate is to be slightly annoying, never to wave content through.
    """
    if len(heads) != 1:
        return set(), False  # octopus merge — no single mechanical result to diff against
    try:
        base = subprocess.run(["git", "-C", str(root), "merge-base", "HEAD", heads[0]],
                              text=True, capture_output=True, check=True).stdout.strip()
        # --write-tree (git >= 2.38) produces the merged tree without touching the index or the
        # worktree, so the gate never mutates the repository it is inspecting.
        r = subprocess.run(["git", "-C", str(root), "merge-tree", "--write-tree",
                            "--merge-base", base, "HEAD", heads[0]],
                           text=True, capture_output=True, check=False)
        tree = r.stdout.strip().splitlines()[0].strip() if r.stdout.strip() else ""
        if r.returncode not in (0, 1) or not re.fullmatch(r"[0-9a-f]{40}", tree):
            return set(), False
        # Compare that mechanical tree against what is actually staged. No --diff-filter: a
        # DELETION staged beyond the mechanical merge result is authored content too (deleting a
        # gated file during conflict resolution is precisely the quiet edit this path exists for).
        d = subprocess.run(["git", "-C", str(root), "diff", "--cached", "--name-only", tree],
                           text=True, capture_output=True, check=True).stdout
        return {ln.strip() for ln in d.splitlines() if ln.strip()}, True
    except Exception:
        return set(), False


def evaluate(root: Path, cfg: dict, message: str,
             forced: str | None = None) -> tuple[bool, str, str]:
    """(allowed, verdict, reason). Pure decision logic, so tests can drive it without a commit.

    The `reason` string is written to the log verbatim and shown to the user, so it must state
    what actually happened — a merge that was only partly checked must never log as if it were
    fully vouched for. `verdict` is the log's second column and MUST come from the V_* vocabulary
    in verification_gate: the caller used to infer it from the reason string, which is how an
    override once logged as "pass" and silently retired the watchdog's override counter.

    `forced` names a risk trigger that does not come from matching a path against a pattern
    (today: this commit removes or disables the gate config). Pattern lists are per-project and
    tunable; the gate's own disablement must not depend on how one project tuned its patterns.
    """
    files = staged_files(root)
    merge_note = ""
    heads = _merge_heads(root)
    if heads:
        delta, reliable = _merge_delta(root, heads)
        if reliable:
            if not delta:
                return True, V_PASS, ("merge commit — staged tree matches the mechanical merge exactly; "
                              "its constituents were gated at their own boundaries")
            # Gate ONLY what a human added on top of the mechanical merge.
            files = delta
            merge_note = "merge commit, gating the %d path(s) staged beyond the merge result: " % len(delta)
        else:
            merge_note = ("merge commit whose mechanical result could not be computed — gating the "
                          "FULL staged set (conservative): ")
    if not files and not forced:
        return True, V_PASS, merge_note + "nothing staged"

    # MUST fall back to the defaults. A config that omits risk_patterns (or carries it only as a
    # "//" comment key, as documentation-style configs often do) relies on this fallback — so
    # defaulting to [] made the gate match nothing and pass everything. Caught 2026-07-25 by
    # reading the gate's own log after the first
    # production commit ("no risk trigger" on a commit that plainly touched scripts/harness-gates/).
    # An inert gate that reports "pass" is the exact failure the enforcement-not-prose design note exists to prevent.
    patterns = cfg.get("risk_patterns") or _DEFAULT_PATTERNS
    matched = _risk_matches(files, patterns)
    if forced:
        matched = [forced, *matched]
    if not matched:
        return True, V_PASS, merge_note + "no risk trigger in this commit"

    if _message_override(message, cfg.get("override_tag_regex") or r"\[gate-ok:[^\]]+\]"):
        return True, V_OVERRIDE, merge_note + f"override tag accepted (triggers: {', '.join(matched)})"

    risky = _risk_files(files, patterns)
    if forced:
        # A record vouching for this commit must NAME the config it is switching off, on the same
        # anti-rubber-stamp terms as any other risk path.
        risky |= {CONFIG_REL}
    vdir = cfg.get("verification_dir") or "docs/status/verification"
    max_age = int(cfg.get("record_max_age_days") or DEFAULT_MAX_AGE_DAYS)

    records = staged_records(root, files, vdir)
    if not records:
        return False, V_BLOCKED, (merge_note + f"risk triggers ({', '.join(matched)}) with no "
                                  f"verification record staged under {vdir}/")

    problems: list[str] = []
    for name, rec in records:
        why = _one_record_problems(rec, risky, max_age)
        if not why:
            return True, V_PASS, merge_note + f"bound record {name} covers {', '.join(matched)}"
        problems.append(f"{name}: " + "; ".join(why))
    return False, V_BLOCKED, merge_note + "no staged record BINDS to this diff — " + " | ".join(problems)


def main() -> int:
    root = _repo_root()
    if root is None:
        return 0  # not a git repo: nothing to gate, and never block on infrastructure absence

    # CONFIG FROM THE SAME SOURCE AS RECORDS (an audit finding). Records are read from
    # the git INDEX precisely so on-disk tampering cannot buy a pass — but the config deciding
    # whether to gate AT ALL was read from the worktree, and returned before any logging. Editing
    # one untracked line to {"enabled": false} therefore disabled enforcement persistently and left
    # NO trace in the log, which is quieter than the --no-verify residual we document. Preferring
    # the committed config closes that, and logging the disabled verdict makes an opt-out visible
    # to the watchdog instead of indistinguishable from "never ran".
    cfg = _committed_config(root) or _load_config(root)
    if not cfg:
        return 0  # no config anywhere: the project never opted in

    # IS THIS COMMIT THE ONE TURNING THE GATE OFF? (2026-07-27, ported from the orchestration
    # project.) _committed_config prefers HEAD, so while the disabling commit is being made the
    # gate still runs under the rules in force — and the staged config (or its staged deletion)
    # usually trips the `.claude/` risk pattern. But risk_patterns are per-project and tunable,
    # so the disablement is ALSO a forced trigger that no pattern tuning can drop: whoever turns
    # the gate off may do so; they may not do it invisibly or unvouched.
    forced: str | None = None
    if cfg.get("enabled"):
        staged_cfg = None
        blob = _git(root, "show", f":{CONFIG_REL}")
        if blob:
            try:
                staged_cfg = json.loads(blob)
            except Exception:
                staged_cfg = None
        head_blob = _git(root, "show", f"HEAD:{CONFIG_REL}")
        head_enabled = False
        if head_blob:
            try:
                head_enabled = bool(json.loads(head_blob).get("enabled"))
            except Exception:
                head_enabled = False
        staged_off = (blob and isinstance(staged_cfg, dict) and not staged_cfg.get("enabled")) \
            or (not blob and head_blob and CONFIG_REL in staged_files(root))
        if head_enabled and staged_off:
            forced = DISABLE_TRIGGER
    else:
        _log(root, V_DISABLED, "gate is present but disabled by config", gate="commit")
        return 0

    msg_path = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    message = ""
    if msg_path and msg_path.is_file():
        message = msg_path.read_text(encoding="utf-8", errors="replace")

    try:
        allowed, verdict, reason = evaluate(root, cfg, message, forced)
    except Exception as exc:
        # fail_closed decides who wins when the GATE itself breaks. The decreed default is
        # FAIL-OPEN, LOUD (a process gate is a seatbelt — it must never lock the owner out of
        # committing; see the harness-gates README): on error we warn on stderr and allow.
        # The verdict is FAIL-OPEN, not ERROR (deconflated 2026-07-27): "broke and blocked" and
        # "broke and let an UNEXAMINED commit through" are different events, and the watchdog
        # surfaces the second as its own warning. `"fail_closed": true` opts in to block-on-error.
        if cfg.get("fail_closed", False):
            print(f"\n  ⛔ commit gate errored and fail_closed is set: {exc}\n", file=sys.stderr)
            _log(root, V_ERROR, f"gate error, fail_closed block: {exc}", gate="commit")
            return 1
        print(f"\n  ⚠️  commit gate ERRORED — commit allowed (fail-open). Fix the gate: {exc}\n",
              file=sys.stderr)
        _log(root, V_FAIL_OPEN, f"gate crashed, fail_open — commit UNEXAMINED: {exc}", gate="commit")
        return 0

    if allowed:
        _log(root, verdict, reason, gate="commit")
        return 0

    _log(root, verdict, reason, gate="commit")
    print(f"\n  ⛔ COMMIT BLOCKED — {reason}\n", file=sys.stderr)
    print("  This commit touches a risk trigger, so it needs a verification record that is BOUND\n"
          "  to it: naming every risk file, listing the checks, and citing the evidence you ran.\n"
          "  Write one under the verification dir and stage it, or — if the gate is wrong here —\n"
          "  put [gate-ok: your reason] in the commit message.\n", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
