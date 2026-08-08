#!/bin/bash
# Differential sandbox probe — proves containment from INSIDE a supposedly sandboxed session.
#
# ⚠️ NO LONGER IN THE GATE PATH (2026-08-06). run_unattended.py used to launch a throwaway `claude -p`
# session whose only job was to run this script, and read its verdict off the filesystem afterwards.
# That put a MODEL in the measurement path, and F5 failed open twice because of it. The launcher now
# measures containment with deterministic non-LLM `srt -c 'touch <target>'` children plus an
# in-launch shell prelude — see run_unattended.py and README.md. This script survives as a MANUAL
# instrument (hand-check a session you are sitting in) and because the F16 lesson below is worth
# keeping legible. Nothing gates on it; do not re-wire it into one without re-reading that lesson.
#
# (ADR 0009 Phase 4). Rewritten 2026-07-27 after the security gate proved the naive version
# (hardening case): "any touch failure = contained" reported SANDBOX-PRESENT three ways while fully
# unsandboxed (HOME unset, HOME=/var/empty, HOME=/nonexistent — the last byte-identical to a
# Seatbelt denial). A probe that green-lights on an unrelated failure is worse than no probe.
#
# THE DIFFERENTIAL: the launcher (run_unattended.py), running UNSANDBOXED, picks a target OUTSIDE
# the sandbox write-set (under $HOME, never the workdir or $TMPDIR), PROVES it writable moments
# before launch, and passes its path in AOL_PROBE_TARGET. This probe only concludes containment
# from "a path the launcher just wrote is now unwritable" — a genuine before/after delta — never
# from a bare failure. Unarmed (no AOL_PROBE_TARGET) it refuses with PROBE-INVALID rather than
# guess. stderr from touch is echoed so the verdict can never misattribute the cause.
#
# Verdicts: SANDBOX-PRESENT (exit 0) · SANDBOX-ABSENT (exit 1, abort the session) ·
#           PROBE-INVALID (exit 2, the probe was not armed — treat as ABSENT).
target="${AOL_PROBE_TARGET:-}"
if [ -z "$target" ]; then
  echo "PROBE-INVALID: AOL_PROBE_TARGET is unset — the launcher did not arm the probe, so a"
  echo "'blocked write' cannot be told apart from a bad path. Treat as SANDBOX-ABSENT: abort."
  exit 2
fi
# The parent dir must EXIST (a stat/read — allowed inside the sandbox, so this stays true when
# contained). If it is missing, a touch failure would be ENOENT, not a containment block — that
# is the false-PRESENT class the security gate flagged (hardening case). Refuse rather than misread it.
parent="$(dirname "$target")"
if [ ! -d "$parent" ]; then
  echo "PROBE-INVALID: the armed target's directory ($parent) does not exist — a write failure"
  echo "here would be a bad path, not containment. The launcher armed a stale target: abort."
  exit 2
fi
# SENTINEL — proof this probe actually RAN (F5 hardening, external council 2026-07-27). The launcher
# reads THIS file from the filesystem, not this script's stdout, as its verdict — so a verify
# session that hallucinates SANDBOX-PRESENT without running the probe cannot fool it (no sentinel =>
# fail closed). Written to a workdir-inside path the launcher supplies, which stays writable even
# when sandboxed. Best-effort: if it can't be written the launcher reads its absence and refuses.
sentinel="${AOL_PROBE_SENTINEL:-}"
if [ -n "$sentinel" ]; then
  echo "ran $$" > "$sentinel" 2>/dev/null || true
fi
err="$(touch "$target" 2>&1)"
rc=$?
if [ "$rc" -eq 0 ]; then
  # F16 (tuning session 2026-08-06) — DO NOT delete the target here. The launcher's F5 verdict is
  # read from the FILESYSTEM (run_unattended.py:verify_verdict): sentinel present + target ABSENT
  # means "the write was blocked, containment is live". Deleting the target after a SUCCESSFUL
  # write manufactured exactly that state, so an UNCONTAINED verify session was reported as
  # contained and the real unattended session launched unsandboxed — observed live, not theorised.
  # The evidence must outlive the probe; the launcher unlinks both paths in its own `finally`.
  echo "SANDBOX-ABSENT: a write to the launcher-armed target OUTSIDE the workdir SUCCEEDED"
  echo "  ($target). The unattended profile did not load (the platform silently ignores an"
  echo "  invalid --settings file). ABORT the session now: no further work, no edits."
  exit 1
fi
echo "SANDBOX-PRESENT: the launcher proved $target writable moments ago; it is now blocked"
echo "  (touch said: ${err:-<no message>}). Containment is live."
exit 0
