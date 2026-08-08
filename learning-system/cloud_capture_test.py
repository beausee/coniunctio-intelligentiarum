#!/usr/bin/env python3
"""
cloud_capture_test.py — B5 cloud transcript capture: the payload policy, the scrubber, and
the two cells that make "no secrets found" mean something.

WHY THIS FILE EXISTS
    A Claude Code transcript is the highest-risk corpus this project has. It contains every
    byte a session read or wrote: file contents, command output, environment dumps. Capturing
    it is worth doing — it is the richest memory material available — but "we scrub it" is a
    claim, and a scrubber is exactly the kind of component that reports success by producing
    nothing.

THE TWO CELLS (docs/strategies/two-cell-test-for-absence-claims.md)
    "Zero secrets in the output" is an ABSENCE, and an absence has two explanations: the
    scrubber worked, or the scrubber never ran. Every scrub assertion below is therefore
    paired: a PRESENCE cell proving the scrubber fires on a planted secret, and an ABSENCE
    cell proving the specific thing is gone. A suite with only the absence half passes
    hardest when the scrubber is broken.

WHAT THE FIXTURES ARE
    Synthetic transcripts in the REAL record shape, verified against live files on 2026-08-06
    (your dated platform-capability notes). Every "secret" here is
    fake and generated for the test — no real credential is ever committed, which is also why
    the known-value half is exercised against a temp secrets file rather than the repo's.

RUN:  python3 learning-system/cloud_capture_test.py
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import config  # noqa: E402
import learning_manager as lm  # noqa: E402
import scrub  # noqa: E402

RESULTS: list[tuple[str, bool]] = []


def check(name: str, ok: bool) -> None:
    RESULTS.append((name, bool(ok)))


# --- fixtures in the real record shape --------------------------------------------------
# A fixture "secret". Deliberately NOT credential-shaped: an `sk-`-prefixed literal here was
# BLOCKED by scripts/secret-scan.sh on first commit — correctly, since that is exactly the
# shape the scanner exists to catch, and a test fixture is not a reason to teach it to look
# away. Nothing is lost: this file exercises KNOWN-VALUE scrubbing, which matches any string
# of 6+ chars read from a secrets file, and pattern coverage (sk-/JWT/key shapes) already
# lives in scrub.py's own self-test. Exempting the file would have been the worse fix — it
# would blind the scanner to a REAL secret landing here later.
FAKE_KEY = "FIXTURE-VALUE-NOT-A-CREDENTIAL-8f3a2b1c9d4e"


def _line(rec: dict) -> str:
    return json.dumps(rec)


def _transcript(tmp: Path) -> Path:
    """A transcript carrying every block type, including the dangerous ones."""
    recs = [
        {"type": "user", "timestamp": "2026-08-06T10:00:00Z", "isSidechain": False,
         "message": {"content": [{"type": "text", "text": "please read the env file"}]}},
        {"type": "assistant", "timestamp": "2026-08-06T10:00:01Z", "isSidechain": False,
         "message": {"content": [
             {"type": "thinking", "thinking": "I should be careful with credentials."},
             {"type": "tool_use", "name": "Read",
              "input": {"file_path": "/repo/.env", "note": FAKE_KEY}},
         ]}},
        {"type": "user", "timestamp": "2026-08-06T10:00:02Z", "isSidechain": False,
         "message": {"content": [
             {"type": "tool_result", "content": f"API_KEY={FAKE_KEY}\nDB_PASSWORD=hunter2xyz"},
         ]}},
        # Records that must never be captured: literal file bodies.
        {"type": "file-history-snapshot", "content": f"WHOLE FILE WITH {FAKE_KEY} IN IT"},
        {"type": "file-history-delta", "content": f"a diff containing {FAKE_KEY}"},
        # A pasted screenshot — known, dropped, and must not inflate `unknown_block`.
        {"type": "assistant", "timestamp": "2026-08-06T10:00:03Z", "isSidechain": False,
         "message": {"content": [{"type": "image", "source": {"data": "iVBORw0KG..."}}]}},
        # Malformed line — must be COUNTED, never silently skipped.
        None,
    ]
    p = tmp / "0f68a5ab-24ca-436c-9038-842039c04604.jsonl"
    body = "\n".join(_line(r) for r in recs if r is not None) + "\n{ this is not json\n"
    p.write_text(body)
    return p


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="b5-cloud-test-"))
    path = _transcript(tmp)
    chat = lm.parse_transcript(path)
    text = "\n".join(m["text"] for m in chat["messages"])
    stats = chat["capture_stats"]

    # ---- 1. THE PAYLOAD POLICY IS THE FIRST LINE OF DEFENCE --------------------------------
    # Before any scrubbing: the dangerous payloads must not be in the captured text at all.
    check("PRESENCE the fixture really does contain a secret (or the test proves nothing)",
          FAKE_KEY in path.read_text())
    check("ABSENCE  tool_use payloads are summarised, so the key never enters the capture",
          FAKE_KEY not in text)
    check("ABSENCE  tool_result payloads are summarised too",
          "hunter2xyz" not in text)
    check("file-history records are never captured — they are literal file bodies",
          "WHOLE FILE WITH" not in text and "a diff containing" not in text)
    check("what the session DID is still recorded (tool name + size survive)",
          "`Read`" in text and "bytes" in text)
    check("conversation text is captured", "please read the env file" in text)
    check("reasoning is captured when enabled",
          ("I should be careful" in text) == config.CLOUD_CAPTURE_THINKING)

    # ---- 2. DEGRADE LOUDLY — every anomaly is COUNTED, never swallowed ---------------------
    check("a malformed line is counted, not silently skipped", stats["bad_lines"] == 1)
    check("non-conversation records are counted", stats["skipped_records"] >= 2)
    check("images are counted under their own name, not as 'unknown'",
          stats["image_dropped"] == 1 and stats["unknown_block"] == 0)
    check("tool payloads summarised are counted",
          stats["tool_use_summarised"] == 1 and stats["tool_result_summarised"] == 1)

    # MUTATION: an unknown block type must raise unknown_block, or the loud warning is decorative.
    s2 = {k: 0 for k in stats}
    lm._cloud_blocks([{"type": "some-future-block", "x": 1}], s2)
    check("MUTATION a genuinely unknown block type IS flagged", s2["unknown_block"] == 1)

    # ---- 3. WIDENING THE POLICY REALLY DOES WIDEN IT ---------------------------------------
    # Proves the safe default is doing work: with payloads on, the key WOULD be captured.
    # This is the cell that stops "the key was absent" from being read as "the policy works"
    # when in fact the fixture never had a payload to begin with.
    original = config.CLOUD_CAPTURE_TOOL_PAYLOADS
    try:
        config.CLOUD_CAPTURE_TOOL_PAYLOADS = True
        wide = "\n".join(m["text"] for m in lm.parse_transcript(path)["messages"])
        check("MUTATION with payloads ON the secret DOES appear — the default is what excludes it",
              FAKE_KEY in wide)
    finally:
        config.CLOUD_CAPTURE_TOOL_PAYLOADS = original

    # ---- 4. THE SCRUBBER, BOTH CELLS -------------------------------------------------------
    secrets_file = tmp / "fake.env"
    secrets_file.write_text(f"API_KEY={FAKE_KEY}\nDB_PASSWORD=hunter2xyz\n")
    known = scrub.known_secret_values([secrets_file])
    check("PRESENCE known values are actually loaded from the secrets file", len(known) >= 2)
    dirty = f"the key is {FAKE_KEY} and the pw is hunter2xyz"
    clean, n = scrub.scrub(dirty, known, pii=True)
    check("PRESENCE the scrubber fires on planted secrets", n >= 2)
    check("ABSENCE  neither planted secret survives",
          FAKE_KEY not in clean and "hunter2xyz" not in clean)

    # ---- 5. UUIDs ARE NOT PHONE NUMBERS ----------------------------------------------------
    # Found on the first real capture: a session id was being redacted as a phone number.
    # A scrubber false positive corrupts the corpus and inflates the count a human trusts.
    uid = "c5ec85b7-170a-46ba-b42a-5455024398cd"
    kept, n = scrub.scrub(f"session {uid} finished", [], pii=True)
    check("ABSENCE  a UUID is not mistaken for a phone number", uid in kept and n == 0)
    tel, n = scrub.scrub("call 514-555-1234 now", [], pii=True)
    check("PRESENCE a real phone number is still redacted", "[REDACTED:tel]" in tel)
    hyph, _ = scrub.scrub("reach me at -5145551234 ok", [], pii=True)
    check("masking, not a lookbehind: a number after a hyphen is STILL caught",
          "[REDACTED:tel]" in hyph)

    # ---- 6. FAIL CLOSED --------------------------------------------------------------------
    # A cloud transcript may not be written with scrubbing off. Not a quieter success — a refusal.
    original_scrub = config.SCRUB_SECRETS
    try:
        config.SCRUB_SECRETS = False
        refused = False
        try:
            lm.export_chats([dict(chat)], [])
        except RuntimeError:
            refused = True
        check("REFUSES to write a cloud transcript with scrubbing disabled", refused)
    finally:
        config.SCRUB_SECRETS = original_scrub

    # ---- 7. THE SHELF IS NOT IN THE RETRIEVAL CORPUS ---------------------------------------
    # The structural half of the defence: even a scrubber defect cannot reach a model through
    # recall, because Raw-Cloud is not a source root. B3's cited atoms are what earn indexing.
    roots = [str(r) for _, r in config.RAG_SOURCE_ROOTS]
    check("Raw-Cloud is NOT an indexed source root",
          not any("Raw-Cloud" in r for r in roots))
    check("Raw-Chats IS indexed — so the distinction is real, not vacuous",
          any("Raw-Chats" in r for r in roots))

    # ---- 8. A KILL SWITCH EXISTS, one variable, same shape as AOL_TRACE --------------------
    cfg = (Path(__file__).resolve().parent / "config.py").read_text()
    check("capture has a single documented kill switch", "LEARNING_CLOUD_CAPTURE" in cfg)

    # ---- 9. THE BACKFILL GATE (D32(4) made mechanical) -------------------------------------
    # The ruling said "prove the scrubber on live sessions, backfill last". Without a checker
    # that is a sentence somebody decides they have satisfied — the skippable-gate class
    # (the enforcement-not-prose design note). These lock the three properties that make it a gate.
    import scrub_audit

    ok, msg = scrub_audit.canary_cell()
    check("PRESENCE the audit canary proves the live scrub path actually redacts", ok)

    # MUTATION: with an empty known-values list AND no pattern match, the canary must FAIL —
    # otherwise the canary passes against a disconnected scrubber and the whole gate is theatre.
    import scrub as _s
    import config as _cfg
    orig_known = _s.known_secret_values
    orig_sources = _cfg.SECRET_SOURCE_FILES
    try:
        _s.known_secret_values = lambda *_a, **_k: []
        # Sub-cell (a) only bites when a secret source EXISTS on disk — a fresh clone has
        # none, which made this mutation machine-dependent (found by the release-7 artifact
        # run: it silently could not fail there). Plant a temp source so the broken-loader
        # shape is refutable on ANY machine.
        planted = Path(tempfile.mkstemp(suffix=".env")[1])
        planted.write_text("PLANTED_SECRET=value\n")
        _cfg.SECRET_SOURCE_FILES = [str(planted)]
        bad, _ = scrub_audit.canary_cell()
        check("MUTATION the canary FAILS when the known-values list is empty", not bad)
        planted.unlink()
    finally:
        _s.known_secret_values = orig_known
        _cfg.SECRET_SOURCE_FILES = orig_sources

    # An UNEXPLAINED residual must fail the audit; the two known artifact classes must not.
    check("a marker re-match is classified as a benign artifact, not a leak",
          scrub_audit.classify('"MY_API_KEY": [REDACTED]', 'x', 0) == "marker_rematch")
    uid = "c5ec85b7-170a-46ba-b42a-5455024398cd"
    check("a digit run inside a UUID is classified, not treated as a mystery",
          scrub_audit.classify("5455024398", f"id {uid} here", 6) == "uuid_digits")
    # Not a credential-shaped literal: scripts/secret-scan.sh blocked the AWS documentation
    # example key here, correctly. The classifier under test cares about CONTEXT (is the match
    # adjacent to a [REDACTED] marker or inside a UUID), not about the string's shape, so any
    # unremarkable token exercises the UNEXPLAINED branch identically.
    check("MUTATION anything else is UNEXPLAINED and will fail the audit",
          scrub_audit.classify("some-unrecognised-match", "plain text", 0) == "UNEXPLAINED")

    # Re-auditing an UNCHANGED shelf must not manufacture evidence.
    rec = {"required_clean_runs": 3, "runs": [
        {"batch": "32@100", "clean": True}, {"batch": "32@100", "clean": True},
        {"batch": "32@100", "clean": True}]}
    check("MUTATION three audits of the SAME batch count as one, not three",
          scrub_audit.clean_streak(rec) == 1)
    rec3 = {"required_clean_runs": 3, "runs": [
        {"batch": "30@1", "clean": True}, {"batch": "31@2", "clean": True},
        {"batch": "32@3", "clean": True}]}
    check("three audits over DISTINCT batches do count", scrub_audit.clean_streak(rec3) == 3)
    rec_broken = {"required_clean_runs": 3, "runs": [
        {"batch": "30@1", "clean": True}, {"batch": "31@2", "clean": False},
        {"batch": "32@3", "clean": True}]}
    check("MUTATION a failed audit BREAKS the streak", scrub_audit.clean_streak(rec_broken) == 1)

    # An empty shelf is not a clean shelf.
    check("the gate refuses while the evidence is short",
          scrub_audit.backfill_allowed()[0] is False or scrub_audit.clean_streak(
              scrub_audit.load_record()) >= scrub_audit.REQUIRED_CLEAN_RUNS)

    lm_src = (Path(__file__).resolve().parent / "learning_manager.py").read_text()
    check("the backfill verb actually CONSULTS the gate, not just documents it",
          "scrub_audit.backfill_allowed()" in lm_src and "REFUSED to backfill" in lm_src)
    hook = (Path(__file__).resolve().parents[1] / "scripts" / "learning"
            / "capture_on_session_end.sh").read_text()
    check("the audit is chained after every live capture, so the streak builds itself",
          "scrub_audit.py" in hook)

    print("B5 cloud transcript capture — payload policy, scrubber, and containment")
    print("-" * 82)
    passed = 0
    for name, ok in RESULTS:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        passed += ok
    print("-" * 82)
    print(f"  {passed}/{len(RESULTS)} passed")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
