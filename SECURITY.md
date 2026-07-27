# Security policy

## Reporting

If you find a vulnerability — for example, a way to make the verification gate pass a change it should
block — please **open a GitHub security advisory** (Security → Report a vulnerability) rather than a
public issue, so it can be fixed before it's broadly known. Thank you.

## Scope and honest posture

Coniunctio's hooks are a **process seatbelt**, not a containment boundary. Read these limits before
relying on them:

- **The verification gate fails open, loud.** By design, an internal error in the gate warns on
  stderr, logs the verdict `ERROR`, and ALLOWS the commit rather than locking you out — and the
  SessionStart watchdog counts those errors, so a broken gate cannot masquerade as a passing one. Set
  `"fail_closed": true` in `.claude/harness-gates.json` if you want block-on-error.
- **Merges are gated on the DELTA.** A merge's staged diff is the union of every change on the
  branch, so demanding one record naming all of it is paperwork rather than evidence — each
  constituent was gated when it was made. So the gate reconstructs what the merge would have
  produced mechanically (`git merge-tree`) and gates only what is staged *beyond* it: conflict
  resolutions and anything else authored during the merge are checked like any other change. If
  that mechanical result cannot be computed (octopus merge, older git), the gate falls back to
  gating the **whole** staged set rather than waving it through. The bounded residual: merging a
  branch whose commits were themselves ungated (made elsewhere, or with `--no-verify`) inherits
  their gap — the gate checks the commit boundary, not the branch's history.
- **Secrets are scanned at the commit and push boundaries** (`scripts/secret-scan.sh`, called by the
  `pre-commit` / `pre-push` shims): high-confidence patterns only — a tripwire, not a guarantee. If
  the scanner is missing the shims warn and allow, because a hook that bricks every commit is an
  outage, and a visible gap beats a silent outage.
- **The gate parses no commands.** Enforcement runs in a git `commit-msg` hook that reads the staged
  set directly from git, which *deletes* (rather than patches) the command-obfuscation bypass class of
  the earlier PreToolUse design. The honest residuals: `git commit --no-verify` skips any commit-msg
  hook — an explicit, typed, visible act — and git never runs `commit-msg` for cherry-pick, revert,
  rebase, or `git am` at all, which is a git fact no commit-side fix changes. That second class is
  why `pre-push` re-scans every outgoing commit with the same rules (`push_gate.py`) and
  `pre-applypatch` covers `git am` at apply time. The gate stops an *accidental* skip; it is not a
  barrier against an actor deliberately evading its own gate.
- **The record binds to the diff** (since 2026-07-25): it must name every risk-triggering path in the
  staged set, carry non-empty evidence, sit inside a freshness window, and is read from the git
  *index*, not the worktree. What it still cannot prove: that the review the record describes really
  ran. Treat "a binding record exists" as strong process evidence, not as proof of review.

- **The gate must be able to RUN.** Git silently ignores a hook without the execute bit, so a
  checkout that loses file modes (an agent's file-write, `unzip` without `-X`, `core.fileMode=false`)
  can leave a repo that looks gated and is not. The session hook now repairs the bit and every
  health signal reports an unrunnable hook as **DOWN** — but if you wire the hooks by hand, check
  `ls -l scripts/git-hooks/`.
- **Turning the gate off is a committed act.** The gate reads its own config from the committed tree,
  not the worktree, so an untracked local edit to `.claude/harness-gates.json` no longer disables
  enforcement — and a genuine, committed opt-out is written to the log as `disabled` rather than
  leaving silence. `--no-verify` remains the visible, per-commit escape hatch.

## Secrets

This repository contains no secrets and none should ever be committed to it. The `.gitignore` excludes
common secret paths; if you add a tool that reads credentials, keep the values outside the repo.
