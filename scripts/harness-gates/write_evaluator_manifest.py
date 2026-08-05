#!/usr/bin/env python3
"""write_evaluator_manifest.py — refresh the off-repo evaluator-set manifest (ADR 0011).

WHAT
  Hashes every file in the evaluator set (`evaluator_set` in docs/harness/rule-owners.json) and
  writes the result to ~/.claude/harness/<project>.evaluator.sha256 — the OFFLINE reference the
  SessionStart tripwire (session_gate.py) falls back to when `git fetch origin main` fails.

WHY OFF-REPO
  A reference inside the seat's write scope is not a reference: the original ADR 0011 draft used
  git HEAD, and committing a tamper zeroed the divergence. The home-dir file sits outside the
  repo the permission rules scope to, and it is only rewritten HERE — a script the owner-gated
  push ritual runs, so refreshing the reference rides on the same human gate as the push itself.

WHAT IT ATTESTS TO — `--rev` vs the working tree (security review F1, 2026-07-29)
  Prefer `--rev <commit-ish>`: the manifest then records the COMMITTED tree of that commit. The
  pre-push hook passes the sha it is pushing, so the reference describes history rather than
  disk. This is not a nicety — with the worktree form, a tamper that was never committed got
  hashed INTO the reference at the next push, and the next offline session printed
  "🔒 evaluator set: matches" over a tampered file, where the same state with no manifest at all
  had printed the honest "🚨 NO REFERENCE … UNVERIFIED". The worktree form remains the default
  only so a standalone hand-run still works; it stamps no `rev`, and the tripwire labels such a
  manifest "WORKTREE-hashed — weaker" in the banner.

IT ALSO PINS THE REMOTE (rank 13, 2026-07-29)
  The file records `origin` — the resolved URL of the remote this push went to. The tripwire's
  strong reference is a FRESH FETCH, which is only "external" while `origin` still points at the
  owner's remote; repointing it at a bare repo the seat just created and pushing the tamper there
  made a committed tamper read as "matches origin/main (freshly fetched)". This field is the only
  record of where the reference is supposed to come from, and it is read on EVERY session, not
  just offline ones.

WHEN IT RUNS
  At each owner-gated push (scripts/git-hooks/pre-push calls it with --rev), or standalone:
      python3 scripts/harness-gates/write_evaluator_manifest.py [--root PATH] [--rev SHA]

GOTCHAS
  * Loud on failure BY DESIGN — unlike session_gate (a hook that must never break a session),
    this is a deliberate ritual step: no evaluator_set declared, a declared path that escapes the
    repo, an unreadable rev, or an unwritable destination exits nonzero so the ritual notices. A silently skipped refresh is how
    the offline reference rots (ADR 0011's honest residual — which is also why the tripwire
    prints the manifest's age). The pre-push hook therefore WRAPS this call: loud here must not
    mean a bricked push.
  * Hashing/path logic is IMPORTED from session_gate so writer and reader can never disagree on
    what the set contains, how a commit is hashed, or where the manifest lives. Keep it that way.
  * The `written` date feeds the tripwire's age line; Path.home() honors $HOME, which is how the
    mutation suite redirects the destination to a temp dir.
  * HONEST RESIDUAL: pre-push runs BEFORE the transfer, so a refresh also happens for a push that
    is later rejected (non-fast-forward) or for `--dry-run`. The manifest therefore attests to "a
    commit this seat made and offered", not "a commit the remote accepted" — which is why
    origin/main, freshly fetched, remains the strong reference and this stays the fallback.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

# Same-directory import: the single source of truth for set membership, hashing and the
# manifest's location. session_gate has no side effects on import.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from session_gate import (_evaluator_paths, _hash_rev, _hash_worktree,  # noqa: E402
                          _manifest_path, _resolved_origin_url, _textually_invalid_paths,
                          _worktree_escaped_paths)


def main() -> int:
    ap = argparse.ArgumentParser(description="Write the off-repo evaluator-set manifest (ADR 0011).")
    ap.add_argument("--root", help="repo root (default: git rev-parse --show-toplevel)")
    ap.add_argument("--rev", help="attest to this commit-ish instead of the working tree — what "
                                  "the push ritual passes (the sha being pushed). See the header: "
                                  "the worktree form can absorb an uncommitted tamper.")
    args = ap.parse_args()

    if args.root:
        root = Path(args.root).resolve()
    else:
        out = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, timeout=5)
        if out.returncode != 0 or not out.stdout.strip():
            print("write_evaluator_manifest: not inside a git repo and no --root given", file=sys.stderr)
            return 1
        root = Path(out.stdout.strip())

    paths = _evaluator_paths(root)
    if paths is None:
        print(f"write_evaluator_manifest: no `evaluator_set` declared in {root} — "
              "nothing to snapshot (ADR 0011 not adopted?)", file=sys.stderr)
        return 1

    # A declared path that escapes the repo is refused OUTRIGHT here, where the tripwire only
    # rejects it and carries on (rank-9 defect 3). Different postures on purpose: the tripwire is
    # a reporter that must keep reporting, this is a ritual step that WRITES the reference — and a
    # reference built partly from files outside the repo is a poisoned artefact, not a partial one.
    #
    # BOTH KINDS OF BAD PATH REFUSE HERE, though the tripwire treats them differently (rank-9
    # round 2). Illegal TEXT is a declaration bug; a sound declaration whose worktree location now
    # points outside the repo is a tamper signal — and for a WRITER the consequence is the same,
    # only worse: _hash_worktree yields nothing for such a path, so carrying on would silently
    # produce a reference missing everything under it, an artefact that reads as "fewer files were
    # ever watched" from then on. The pre-push hook wraps this call, so a refusal warns rather
    # than bricking the push (T11).
    bad = _textually_invalid_paths(paths) + _worktree_escaped_paths(root, paths)
    if bad:
        for p, why in bad:
            print(f"write_evaluator_manifest: declared evaluator path {p!r} {why}", file=sys.stderr)
        print("write_evaluator_manifest: refusing to snapshot a set that reaches outside the repo "
              f"— fix `evaluator_set` in {root}/docs/harness/rule-owners.json", file=sys.stderr)
        return 1

    # A named --rev that cannot be hashed is an ERROR, never a quiet downgrade to the worktree:
    # silently attesting to disk when the ritual asked for a commit is precisely the substitution
    # F1 was about, and it would be invisible in the resulting file.
    rev: str | None = None
    if args.rev:
        files = _hash_rev(root, args.rev, paths)
        if files is None:
            print(f"write_evaluator_manifest: cannot read rev {args.rev!r} in {root} — refusing to "
                  "fall back to the working tree (a worktree-hashed reference can absorb an "
                  "uncommitted tamper; security review F1)", file=sys.stderr)
            return 1
        resolved = subprocess.run(["git", "-C", str(root), "rev-parse", args.rev],
                                  capture_output=True, text=True, timeout=5)
        rev = resolved.stdout.strip() if resolved.returncode == 0 else args.rev
    else:
        files = _hash_worktree(root, paths)

    # PIN THE REMOTE, NOT JUST THE CONTENT (rank 13, 2026-07-29). The tripwire's strong reference
    # is "whatever `origin` resolves to at check time", and `git remote set-url` is one free
    # command: pointing origin at a bare repo the seat just created and pushing a tamper there
    # made the banner print "matches origin/main (freshly fetched)" over it. Recording the URL
    # this owner-gated push actually talked to gives the tripwire something to compare against —
    # resolved through `git remote get-url`, so an insteadOf rewrite cannot pin one URL while the
    # fetch uses another. null when this clone has no origin: "not pinned", never a mismatch.
    origin_url, _why = _resolved_origin_url(root)
    mp = _manifest_path(root)
    mp.parent.mkdir(parents=True, exist_ok=True)
    mp.write_text(json.dumps({
        "//": "Off-repo evaluator-set reference (ADR 0011). Written ONLY by "
              "scripts/harness-gates/write_evaluator_manifest.py at owner-gated pushes; read by "
              "session_gate.py's tripwire when origin/main is unreachable, and — for `origin` — "
              "on every session, as the pin the live remote URL is checked against. Hand-editing "
              "this defeats its purpose.",
        "project": root.name,
        "written": date.today().isoformat(),
        # null = hashed from the WORKING TREE (weaker: may include uncommitted edits). A sha means
        # the entry below is the committed tree of that commit. The tripwire prints which it got.
        "rev": rev,
        # The remote this push went to, resolved. The tripwire flags a live URL that disagrees.
        "origin": origin_url,
        "files": files,
    }, indent=1, sort_keys=False) + "\n", encoding="utf-8")
    print(f"evaluator manifest: {len(files)} files @ {rev[:7] if rev else 'WORKTREE'} "
          f"from {origin_url or 'no origin'} -> {mp}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
