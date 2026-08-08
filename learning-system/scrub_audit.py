#!/usr/bin/env python3
"""
scrub_audit.py — turn "the scrubber has a clean record on live captures" from a sentence
into a number the backfill gate can read.

WHY THIS EXISTS
    the owner's 00-MASTER D32(4) ruling split the backfill in two: park a raw copy first, prove
    the scrubber on live sessions, backfill last. The parking is done. But "prove the
    scrubber" had no mechanism — it was a judgement call, which means the backfill would
    have been unblocked by whoever felt ready. That is precisely the skippable-gate class
    this project has already paid for (the enforcement-not-prose design note: enforcement, not prose). A rule with no
    checker is a rule that fires when someone remembers it.

WHAT A CLEAN AUDIT MEANS — three conditions, all required
    1. CANARY (the presence cell). A synthetic secret is pushed through the LIVE scrub path —
       the real known-values list loaded from secrets/, the real patterns — and must come
       back redacted. This is what stops "no residuals found" from being satisfied by a
       scrubber that is disconnected, misconfigured, or reading an empty secrets list. An
       absence test alone passes hardest when the machine is most broken
       (docs/strategies/two-cell-test-for-absence-claims.md).
    2. NO UNEXPLAINED RESIDUALS (the absence cell). Every note on the shelf is re-scrubbed.
       A second pass finding matches is NOT automatically a failure — two artifact classes
       are known and benign — but every match must fall into a named class. Anything else
       is UNEXPLAINED and fails the audit. The classification is the point: "13 residuals,
       all artifacts" is a finding; "13 residuals" is noise; "0 residuals" would have been
       a lie.
    3. NON-EMPTY. At least one note must have been scanned. "Nothing to audit" and
       "everything was clean" must never produce the same verdict.

WHY CONSECUTIVE RUNS, AND WHY OVER *DIFFERENT* CAPTURES
    One clean audit proves the scrubber handled the sessions that happened to exist. The
    gate requires N clean audits over DISTINCT capture batches — an audit only counts as a
    new data point if new notes have appeared since the last one. Re-running the audit on an
    unchanged shelf cannot manufacture confidence, which it otherwise trivially could.

RUN
    python3 learning-system/scrub_audit.py            # audit and record
    python3 learning-system/scrub_audit.py --status   # is the backfill unblocked yet?
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import config  # noqa: E402
import scrub  # noqa: E402

RECORD = config.REPO_ROOT / "docs" / "status" / "learning" / "scrub-audit.json"

# How many clean audits over distinct capture batches unblock the backfill. A VALUE (ADR
# 0008): env-overridable, because how much evidence is enough is a judgement about this
# corpus, not a property of the mechanism.
REQUIRED_CLEAN_RUNS = int(__import__("os").environ.get("LEARNING_SCRUB_AUDIT_RUNS", "3"))

# A canary that is deliberately NOT credential-shaped in source — scripts/secret-scan.sh
# blocks `sk-`-prefixed literals, correctly, and a test fixture is not a reason to teach the
# scanner to look away. It is registered as a known value at audit time, which is the path
# that actually matters: it proves the known-value list is loaded and applied.
CANARY = "SCRUB-AUDIT-CANARY-d41d8cd98f00b204"

_UUID = re.compile(r'\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b')


def canary_cell() -> tuple[bool, str]:
    """PRESENCE: is the live scrub path working END TO END right now?

    TWO SUB-CELLS, because the first version of this had a hole its own mutation test found.
    Injecting the canary into the known-values list proves `scrub()` can replace a string —
    but it passes just as happily when the secrets load returns NOTHING, which is the failure
    that actually matters. A canary you hand-deliver is not a canary.

      (a) LOADING — if any configured secret source exists on disk, the load must produce
          values. Zero values from a present secrets store is a broken pipeline reporting
          success, and it is the exact shape that makes an audit clean for the wrong reason.
      (b) SUBSTITUTION — the canary, routed through the same call the capture path uses,
          must come back redacted.

    Both must hold. Either alone is satisfiable by a broken scrubber.
    """
    sources = [Path(f) for f in config.SECRET_SOURCE_FILES]
    present = [f for f in sources if f.exists()]
    known = scrub.known_secret_values(config.SECRET_SOURCE_FILES)
    if present and not known:
        return False, (f"{len(present)} secret source file(s) exist but the load produced ZERO "
                       f"known values — the known-value scrub is inert, not clean")
    # NB: the canary is appended to a copy rather than written as a one-element list literal
    # inline. A bracketed all-caps name is exactly the shape check-harness treats as an
    # unfilled template placeholder, and it failed the harness check twice — once for the
    # code, once for the comment explaining the code. A false positive, but the fix belongs
    # here rather than in a detector that is right about every other case.
    candidates = list(known)
    candidates.append(CANARY)
    text = "the value is " + CANARY + " and that is all"
    cleaned, n = scrub.scrub(text, candidates, pii=config.SCRUB_PII)
    if CANARY in cleaned or n < 1:
        return False, f"canary SURVIVED the scrubber (redactions={n}) — scrubbing is not working"
    return True, f"canary redacted; {len(known)} known values loaded from {len(present)} source(s)"


def classify(match: str, note_text: str, start: int) -> str:
    """Name the artifact class of one residual match, or 'UNEXPLAINED'.

    Two classes are known and benign:
      marker_rematch — the scrubber matching its OWN output. `"MY_API_KEY": [REDACTED]` still
                       satisfies a `KEY": <value>` pattern, forever. Idempotency artifact.
      uuid_digits    — a digit run inside a UUID. Should be extinct since UUIDs are masked
                       during the PII pass, but the classifier is kept so its RETURN is
                       visible as a regression rather than as a new mystery.
    Anything else is UNEXPLAINED and fails the audit. Adding a class is a deliberate,
    reviewable act — which is the only thing keeping this from becoming a rubber stamp.
    """
    if "[REDACTED" in match:
        return "marker_rematch"
    window = note_text[max(0, start - 40):start + len(match) + 40]
    if any(match in u for u in _UUID.findall(window)):
        return "uuid_digits"
    return "UNEXPLAINED"


def residual_cell(shelf: Path) -> tuple[int, dict, list[dict]]:
    """ABSENCE: re-scrub every note and classify whatever a second pass still matches."""
    counts: dict[str, int] = {}
    unexplained: list[dict] = []
    notes = sorted(shelf.rglob("*.md"))
    for note in notes:
        text = note.read_text(errors="replace")
        pats = list(scrub.PATTERNS) + (list(scrub.PII_PATTERNS) if config.SCRUB_PII else [])
        for pat, _repl in pats:
            for m in pat.finditer(text):
                cls = classify(m.group(0), text, m.start())
                counts[cls] = counts.get(cls, 0) + 1
                if cls == "UNEXPLAINED":
                    unexplained.append({"note": note.name, "match": m.group(0)[:60]})
    return len(notes), counts, unexplained


def batch_signature(shelf: Path) -> str:
    """Identify the capture batch, so re-auditing an unchanged shelf cannot count twice."""
    notes = sorted(shelf.rglob("*.md"))
    newest = max((n.stat().st_mtime for n in notes), default=0)
    return f"{len(notes)}@{newest:.0f}"


def load_record() -> dict:
    if RECORD.exists():
        try:
            return json.loads(RECORD.read_text())
        except Exception:
            pass
    return {"_readme": ("Rolling evidence that the cloud scrubber works on LIVE captures. The "
                        "backfill gate (learning_manager capture-cloud --all) reads this. "
                        "00-MASTER D32(4) — park, prove, then backfill."),
            "required_clean_runs": REQUIRED_CLEAN_RUNS, "runs": []}


def clean_streak(rec: dict) -> int:
    """Consecutive clean audits over DISTINCT batches, most recent first."""
    streak, seen = 0, set()
    for run in reversed(rec.get("runs", [])):
        if not run.get("clean"):
            break
        if run["batch"] in seen:
            continue          # same shelf audited twice — evidence, but not NEW evidence
        seen.add(run["batch"])
        streak += 1
    return streak


def backfill_allowed() -> tuple[bool, str]:
    """The gate itself. Public so learning_manager can refuse without duplicating the rule."""
    rec = load_record()
    have, need = clean_streak(rec), rec.get("required_clean_runs", REQUIRED_CLEAN_RUNS)
    if have >= need:
        return True, f"{have}/{need} clean audits over distinct capture batches"
    return False, (f"BLOCKED: {have}/{need} clean audits over distinct capture batches. "
                   f"Capture more live sessions, run `python3 learning-system/scrub_audit.py` "
                   f"after each, and the backfill unblocks itself. (00-MASTER D32(4))")


def audit(quiet: bool = False) -> int:
    shelf = config.RAW_CLOUD
    rec = load_record()
    ok_canary, canary_msg = canary_cell()
    notes, counts, unexplained = residual_cell(shelf) if shelf.exists() else (0, {}, [])
    clean = bool(ok_canary and notes >= 1 and not unexplained)

    run = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "batch": batch_signature(shelf) if shelf.exists() else "0@0",
        "notes_scanned": notes,
        "canary": ok_canary,
        "residuals": counts,
        "unexplained": unexplained[:20],
        "clean": clean,
    }
    rec.setdefault("runs", []).append(run)
    rec["required_clean_runs"] = REQUIRED_CLEAN_RUNS
    RECORD.parent.mkdir(parents=True, exist_ok=True)
    RECORD.write_text(json.dumps(rec, indent=2, ensure_ascii=False) + "\n")

    if not quiet:
        print(f"scrub audit — {shelf}")
        print(f"  PRESENCE canary : {'PASS' if ok_canary else 'FAIL'} — {canary_msg}")
        print(f"  ABSENCE  notes  : {notes} scanned")
        for k, v in sorted(counts.items()):
            print(f"           {k:16} {v}")
        if notes == 0:
            print("  ⚠️  NOTHING SCANNED — an empty shelf is not a clean shelf.")
        for u in unexplained[:10]:
            print(f"  ✗ UNEXPLAINED {u['note']}: {u['match']!r}")
        print(f"  VERDICT: {'CLEAN' if clean else 'NOT CLEAN'}")
        allowed, why = backfill_allowed()
        print(f"  BACKFILL: {'UNBLOCKED' if allowed else 'blocked'} — {why}")
    return 0 if clean else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1].strip())
    ap.add_argument("--status", action="store_true", help="report the gate without auditing")
    args = ap.parse_args()
    if args.status:
        allowed, why = backfill_allowed()
        print(f"backfill: {'UNBLOCKED' if allowed else 'BLOCKED'} — {why}")
        return 0
    return audit()


if __name__ == "__main__":
    raise SystemExit(main())
