#!/usr/bin/env bash
# secret-scan.sh — the repo's "secrets never in git" tripwire (harness; proven in real use, where it caught real mistakes).
#
# WHAT: greps content for high-confidence secret patterns (private keys, provider API keys,
#   connection strings with inline passwords, JWTs) and blocks known-secret FILENAMES from
#   being tracked. Called by the pre-commit + pre-push hooks in scripts/git-hooks/ (the repo's
#   core.hooksPath), and by hosted CI in `tracked` mode.
# WHY: .gitignore is the first line of defense; this catches the mistake that slips past it —
#   once a secret is committed (let alone pushed), rotation is the only fix.
# GOTCHAS:
#   - Patterns are HIGH-CONFIDENCE on purpose (low false positives) — a tripwire, not a
#     guarantee. Extend PATTERNS with your providers' key shapes when you adopt this harness if needed;
#     never fix a false positive by weakening a real pattern — exempt the file instead.
#   - EXEMPT files may contain pattern-shaped text BY DESIGN: *.example placeholders, this
#     script (it IS the patterns), learning-system/scrub.py (its self-test fixtures are
#     deliberately secret-shaped), the prompt-guard and its benchmark (same reason), the bus
#     test suite (proves scrub-on-write with fake credentials), lockfiles (integrity hashes).
#   - Keep in sync with: SECURITY.md (the policy), .gitignore (BLOCKED_PATHS mirrors its secret globs).
#
# USAGE:
#   scripts/secret-scan.sh staged            # scan the staged diff (pre-commit)
#   scripts/secret-scan.sh range <a> <b>     # scan commits a..b (pre-push)
#   scripts/secret-scan.sh tracked           # scan every tracked file (CI / audit)
# Exit 0 = clean (and the count examined is printed) · 1 = findings (block) · 2 = usage error OR a
#   PRECONDITION failure: not in a git repo, or `tracked` found 0 files. Exit 2 exists so "we
#   looked and it was clean" can never be confused with "we could not look."
set -euo pipefail

# High-confidence content patterns (extended regex, one per line).
PATTERNS=(
  '[A-Za-z0-9]{2,}_secret_[A-Za-z0-9._-]{8,}'      # "<prefix>_secret_..." provider keys
  '-----BEGIN [A-Z ]*PRIVATE KEY-----'             # PEM private keys
  'AKIA[0-9A-Z]{16}'                               # AWS access key id
  'AIza[0-9A-Za-z_-]{35}'                          # Google API key
  'sk-[A-Za-z0-9_-]{20,}'                          # OpenAI-style secret key
  'ghp_[A-Za-z0-9]{36}'                            # GitHub PAT
  'xox[baprs]-[0-9A-Za-z-]{10,}'                   # Slack tokens
  'postgres(ql)?://[^[:space:]:]+:[^[[:space:]@<]+@' # DB URL with inline password ([PLACEHOLDER]/<ref> forms excluded)
  'eyJ[A-Za-z0-9_-]{20,}\.eyJ[A-Za-z0-9_-]{20,}'   # JWT (header.payload, both base64url JSON)
)
# Filenames that must never be tracked, even if content looks clean (mirrors .gitignore's
# secret globs: .env*, secrets/ dirs, *.secrets*, secrets.config).
BLOCKED_PATHS='(^|/)(\.env(\..+)?|[^/]*\.secrets[^/]*|secrets\.config)$|(^|/)secrets/'
# Files allowed to contain pattern-like text (placeholders / the scanner itself / lockfiles /
# the PII-scrubber whose TEST FIXTURES are deliberately secret-shaped).
EXEMPT='(\.example$|secret-scan\.sh$|package-lock\.json$|learning-system/scrub\.py$|scripts/bus/test_core\.py$|scripts/prompt-guard/(prompt_guard|bench)\.py$)'

mode="${1:-}"
joined="$(IFS='|'; echo "${PATTERNS[*]}")"
fail=0

scan_blob() { # $1 = label, stdin = content
  local hits
  hits=$(grep -nE "$joined" - 2>/dev/null | head -5) || true
  if [ -n "$hits" ]; then
    echo "❌ possible secret in: $1"
    echo "$hits" | sed 's/^/     /'
    fail=1
  fi
}

check_name() { # $1 = path (exempt files — e.g. .env.example — are never blocked names)
  echo "$1" | grep -qE "$EXEMPT" && return 0
  if echo "$1" | grep -qE "$BLOCKED_PATHS"; then
    echo "❌ blocked filename (never track secrets files): $1"
    fail=1
  fi
}

# ── A GREEN RUN MUST CARRY ITS DENOMINATOR ───────────────────────────────────────────────────
# This scanner is named as a control in SECURITY.md and invoked by the pre-commit and pre-push
# hooks. It used to exit 0 with NO output in three different "scanned nothing" situations: outside
# a git repo at all, in a repo with zero tracked files, and with an empty staged set. `set -euo
# pipefail` does not help, because `git ls-files` runs in a process substitution whose failure
# never reaches the loop's exit status — so "not a git repository" printed on stderr and the
# control still reported success. Zero findings and zero coverage were indistinguishable.
#
# Now: a missing repo is exit 2 (usage/precondition, distinct from 1 = findings), and every mode
# reports how many files it actually examined. A caller reading only the exit code still gets a
# correct answer; a human reading the output can see the denominator without asking for it.
scanned=0
if ! git rev-parse --git-dir >/dev/null 2>&1; then
  echo "❌ secret-scan: not inside a git repository — nothing could be scanned." >&2
  echo "   This is a PRECONDITION failure, not a clean result. Exit 2." >&2
  exit 2
fi

case "$mode" in
  staged)
    while IFS= read -r -d '' f; do
      check_name "$f"
      echo "$f" | grep -qE "$EXEMPT" && continue
      # Scan only the ADDED lines of the staged diff. NOTE: content is passed via a
      # herestring, NOT piped into scan_blob — a pipeline would run scan_blob in a
      # subshell and silently drop fail=1 (a real bug, found + fixed in the proving
      # project's hook self-test — keep it a herestring).
      added=$(git diff --cached -U0 -- "$f" | grep '^+' | grep -v '^+++' || true)
      scanned=$((scanned+1))
      [ -n "$added" ] && scan_blob "$f (staged)" <<<"$added"
    done < <(git diff --cached --name-only --diff-filter=ACMR -z)
    ;;
  range)
    a="${2:?usage: secret-scan.sh range <old-sha> <new-sha>}"; b="${3:?}"
    while IFS= read -r f; do
      [ -n "$f" ] || continue
      check_name "$f"
      echo "$f" | grep -qE "$EXEMPT" && continue
      added=$(git diff "$a".."$b" -U0 -- "$f" | grep '^+' | grep -v '^+++' || true)
      scanned=$((scanned+1))
      [ -n "$added" ] && scan_blob "$f ($a..$b)" <<<"$added"
    done < <(git diff "$a".."$b" --name-only --diff-filter=ACMR)
    ;;
  tracked)
    while IFS= read -r -d '' f; do
      check_name "$f"
      echo "$f" | grep -qE "$EXEMPT" && continue
      if [ -f "$f" ]; then scanned=$((scanned+1)); scan_blob "$f" < "$f"; fi
    done < <(git ls-files -z)
    ;;
  *)
    echo "usage: secret-scan.sh staged | range <a> <b> | tracked" >&2; exit 2 ;;
esac

if [ "$fail" -ne 0 ]; then
  echo ""
  echo "Secret scan BLOCKED this operation. If this is a false positive, exempt the file or fix"
  echo "the pattern in scripts/secret-scan.sh (and say why in the commit); never bypass with"
  echo "--no-verify silently."
  exit 1
fi

# ZERO EXAMINED IS NOT A CLEAN RESULT — it is an unanswered question, and the two must not share
# an exit code. `tracked` is the audit/CI mode: a repo with nothing tracked cannot have been
# audited, so that is exit 2. `staged`/`range` scan a DIFF, and an empty diff is a legitimate
# state for a hook to see (nothing was proposed), so those report the zero and pass.
if [ "$scanned" -eq 0 ]; then
  if [ "$mode" = "tracked" ]; then
    echo "❌ secret-scan: 0 tracked files examined — the audit did not run." >&2
    echo "   Reporting this as a PRECONDITION failure (exit 2), not as clean." >&2
    exit 2
  fi
  echo "secret scan: 0 files to examine in the $mode set (empty diff — nothing was proposed)."
  exit 0
fi
echo "secret scan: clean — $scanned file(s) examined ($mode)."
exit 0
