#!/usr/bin/env bash
# capture_on_session_end.sh — bank this session's transcript to the vault when it ends.
#
# WHAT: runs `learning_manager.py capture-cloud` for the current project, writing the
#   scrubbed L0 to the Raw-Cloud shelf (which is deliberately NOT an indexed RAG root).
# WHEN: SessionEnd, and PreCompact as a safety copy — compaction is the moment a long
#   session's early turns stop being reachable, so capturing before it is the difference
#   between banking a whole session and banking its tail.
#
# ─────────────────────────────────────────────────────────────────────────────────────
# THIS HOOK MUST NEVER BLOCK A SESSION. It exits 0 unconditionally — on error, on a missing
# interpreter, on a vault that is not mounted, on anything. A memory system that can prevent
# a session from ending is worse than no memory system: the failure lands on the owner's
# workflow rather than on the thing that failed. Output goes to a log, never to the seat's
# context (mailbox pattern — the same rule the bus hooks follow).
#
# WHY --yes IS SAFE HERE AND WOULD NOT BE ELSEWHERE. `capture-cloud` writes only to the
# vault shelf and only ever ADDS notes; it cannot modify the repo, cannot promote anything
# into the retrieval corpus, and cannot reach the commons. The owner's standing ruling
# ("produce automatically, promote deliberately") is exactly this split:
# capture runs unattended, promotion stays gated.
#
# KILL SWITCH: LEARNING_CLOUD_CAPTURE=0 disables it, one variable, same shape as AOL_TRACE=0.
# ─────────────────────────────────────────────────────────────────────────────────────
set -u

root="${CLAUDE_PROJECT_DIR:-$(cd "$(dirname "$0")/../.." && pwd)}"
log="$root/docs/status/learning/cloud-capture.log"
mkdir -p "$(dirname "$log")" 2>/dev/null || true

{
  echo "── $(date -u +%Y-%m-%dT%H:%M:%SZ) session-end capture (${1:-SessionEnd})"
  if [ "${LEARNING_CLOUD_CAPTURE:-1}" = "0" ]; then
    echo "   disabled by LEARNING_CLOUD_CAPTURE=0"
  elif [ ! -f "$root/learning-system/learning_manager.py" ]; then
    # Degrade loudly IN THE LOG, silently to the session. A moved script must not lock
    # anything out — the guard shape adopted from a sibling project, applied to a hook that runs late.
    echo "   learning_manager.py not present at $root — nothing captured"
  else
    cd "$root" || exit 0
    timeout_bin="$(command -v timeout || command -v gtimeout || true)"
    if [ -n "$timeout_bin" ]; then
      "$timeout_bin" 120 python3 learning-system/learning_manager.py capture-cloud --yes 2>&1
    else
      python3 learning-system/learning_manager.py capture-cloud --yes 2>&1
    fi
    echo "   capture exit=$?"
    # Audit immediately after capture. This is what makes D32(4) self-resolving rather than
    # a task somebody has to remember: every live capture is followed by the two-cell check,
    # the clean streak accumulates on its own, and the backfill unblocks itself once the
    # evidence exists. An audit that FAILS is the loud case — it stops the streak, so the
    # backfill stays blocked without anyone deciding to block it.
    python3 learning-system/scrub_audit.py 2>&1 | sed 's/^/   /'
    echo "   audit exit=$?"
    # R1: distillation AUTO-CHAINS after capture — produce automatically, promote
    # deliberately. --limit 2 keeps each run inside the hook's time budget; the backlog
    # drains a couple of notes per session end rather than blocking any single session.
    # Fail-closed on its own: no loaded model, or a starved one, means 0 atoms and a log
    # line, never a blocked session.
    python3 learning-system/distill.py --limit 2 2>&1 | sed 's/^/   /'
    echo "   distill exit=$?"
  fi
} >> "$log" 2>&1

exit 0
