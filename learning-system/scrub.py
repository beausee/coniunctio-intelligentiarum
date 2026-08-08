# OPTIONAL learning module — see learning-system/README.md. Dormant by default.
"""
Secret scrubbing — runs on EVERY chat before it is written to the vault.

Layers:
  1. Known-value scrub: read the repo's real secret files (a CONFIGURABLE list —
     see config.SECRET_SOURCE_FILES), extract the actual secret values, and redact
     those EXACT strings. This reliably catches the project's real DB password /
     API keys wherever they appear in a chat.
  2. Pattern scrub: regex for common secret shapes (keys, tokens, JWTs, DB URLs,
     and KEY=value lines whose key name screams secret).
  3. PII scrub (opt-in via pii=True / config.SCRUB_PII): emails + North-American phone
     numbers. Names are NOT auto-redacted (needs NER — error-prone, would corrupt
     training data); names in the local private vault are accepted. Defense-in-depth
     for the day curated chats are fed back to a CLOUD model (the only real egress path).

Best-effort, not perfect — but the vault is also outside any repo, so this is
defense-in-depth, not the only safeguard. We never want a secret at rest in
training data or baked into a model.

NOTE: redaction labels are deliberately NEUTRAL (no "password"/"secret"/"token"/
"key" words) — otherwise the key-name pattern below would re-match its own output.
"""
import re
from pathlib import Path

# Common secret SHAPES. Specific patterns first. Labels avoid trigger words on purpose.
# These are GENERIC shapes — extend with your provider's key prefixes as needed.
PATTERNS = [

    # ── Added 2026-07-23 after a 1,800-case benchmark (scripts/prompt-guard/bench.py) measured
    # recall at 16.7% on credential formats this list had never been told about. Every shape
    # below was a MEASURED miss, not a guess. Keep in sync with scripts/secret-scan.sh.

    # PEM private keys. Present in the commit tripwire since forever, ABSENT here — the same
    # drift the 2026-07-21 audit caught for Google/Slack, missed again for the highest-value
    # secret shape there is. Benchmark recall on PEM was 0% on merit.
    (re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----'), '[REDACTED:priv-key]'),

    # Prefixed provider tokens. Deliberately prefix-anchored (not entropy-based) to keep the
    # false-positive rate at zero — a random 40-char string is indistinguishable from a git SHA.
    (re.compile(r'\b[sr]k_(?:live|test)_[A-Za-z0-9]{16,}'), '[REDACTED:vendor-key]'),
    (re.compile(r'\bgh[opsur]_[A-Za-z0-9]{20,}'), '[REDACTED:vcs-token]'),
    (re.compile(r'\bgithub_pat_[A-Za-z0-9_]{30,}'), '[REDACTED:vcs-token]'),
    (re.compile(r'\bglpat-[A-Za-z0-9_-]{16,}'), '[REDACTED:vcs-token]'),
    (re.compile(r'\b(?:npm_|dop_v1_|shpat_|hf_|lin_api_|sq0atp-)[A-Za-z0-9_-]{20,}'),
     '[REDACTED:vendor-key]'),
    (re.compile(r'\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{20,}'), '[REDACTED:vendor-key]'),
    (re.compile(r'\bkey-[0-9a-f]{32}\b'), '[REDACTED:vendor-key]'),        # Mailgun
    (re.compile(r'\bAC[0-9a-f]{32}\b'), '[REDACTED:vendor-key]'),          # Twilio SID (case-
    # sensitive AC on purpose: a lowercase 40-hex git SHA must not match)
    (re.compile(r'\b\d{8,10}:[A-Za-z0-9_-]{30,}'), '[REDACTED:bot-token]'),  # Telegram

    # Authorization headers — the value is opaque, but the header name gives certainty.
    (re.compile(r'\b(Authorization\s*:\s*)(?:Bearer|Basic)\s+[A-Za-z0-9+/=._~-]{20,}',
                re.IGNORECASE), r'\1[REDACTED]'),

    # KEY=value ANYWHERE on a line, not only at its start. The anchored rule above missed
    # "here is the credential API_KEY=... for staging" — measured, not hypothesised. Requires a
    # substantial value so prose like "the API_KEY= placeholder" is not swallowed.
    (re.compile(r'(?i)\b(\S*(?:PASSWORD|SECRET|TOKEN|API_KEY|PRIVATE_KEY)\S*\s*[=:]\s*)([^\s"\']{8,})'),
     r'\1[REDACTED]'),

    # ── Round 2 of the same benchmark. Three further measured misses, each fixed with a
    # LOW-FALSE-POSITIVE rule. The remaining misses (a bare 32-hex string, a 40-char opaque
    # token, a password typed from memory) are deliberately NOT chased: they are
    # indistinguishable from an MD5 digest, a git SHA and an ordinary word respectively, so any
    # rule catching them would fire constantly on innocent text — and a guard that cries wolf
    # gets bypassed, which is worse than no guard (the rubber-stamp and containment design notes, the rubber-stamp rule).

    # "my password is <value>" spoken in prose. The value must contain a digit or symbol, so
    # "the password is required" and "the password is wrong" do NOT match — verified by
    # negative cases in bench.py.
    (re.compile(r'(?i)\b(pass(?:word|phrase|code)|pin)(\s*(?:is|=|:)\s*)["\']?'
                r'(?=\S*[0-9!@#$%^&*_+=~?.-])(\S{6,})'), r'\1\2[REDACTED]'),

    # Three-segment base64url tokens that are NOT JWTs (Discord-style bot tokens). Segment
    # lengths are long enough that dotted filenames and version strings cannot match.
    (re.compile(r'\b[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{25,}\b'),
     '[REDACTED:bot-token]'),

    # Azure-style client secrets: a tilde mid-token followed by a long tail. `~` is rare in
    # prose and in paths the tail is short, so requiring 25+ trailing chars keeps this tight.
    (re.compile(r'\b[A-Za-z0-9._-]{2,}~[A-Za-z0-9._~-]{25,}\b'), '[REDACTED:vendor-key]'),
    # Generic "<prefix>_secret_..." / "<prefix>_publishable_..." style keys.
    (re.compile(r'\b[A-Za-z0-9]{2,}_secret_[A-Za-z0-9._-]{8,}'), '[REDACTED:priv-key]'),
    (re.compile(r'\b[A-Za-z0-9]{2,}_publishable_[A-Za-z0-9._-]{8,}'), '[REDACTED:pub-key]'),
    # JWTs (three base64url segments).
    (re.compile(r'eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}'), '[REDACTED:jwt]'),
    # Common cloud / vendor key shapes.
    (re.compile(r'sk-[A-Za-z0-9-_]{20,}'), '[REDACTED:vendor-key]'),
    (re.compile(r'ghp_[A-Za-z0-9]{20,}'), '[REDACTED:vcs-token]'),
    (re.compile(r'AKIA[0-9A-Z]{16}'), '[REDACTED:cloud-key]'),
    # Google API key + Slack tokens — kept in sync with scripts/secret-scan.sh. These two
    # shapes were in the commit tripwire but NOT here (they drifted), so a bare token echoed
    # by a local model could reach the vault unredacted. Added per audit 2026-07-21.
    (re.compile(r'AIza[0-9A-Za-z_-]{35}'), '[REDACTED:google-key]'),
    (re.compile(r'xox[baprs]-[0-9A-Za-z-]{10,}'), '[REDACTED:slack-token]'),
    # JWT header.payload (2-segment): the 3-segment rule above misses a 2-part token, which
    # the tripwire catches. Both shapes now redacted.
    (re.compile(r'eyJ[A-Za-z0-9_-]{20,}\.eyJ[A-Za-z0-9_-]{20,}'), '[REDACTED:jwt]'),
    # password inside a postgres connection string: ...://user:PASSWORD@host
    (re.compile(r'(postgres(?:ql)?://[^:\s/]+:)[^@\s]+(@)'), r'\1[REDACTED:db-creds]\2'),
    # generic credentials inside any URL: scheme://user:PASSWORD@host
    (re.compile(r'(\b[a-z][a-z0-9+.\-]*://[^:\s/]+:)[^@\s]+(@)'), r'\1[REDACTED:url-creds]\2'),
    # KEY = value / KEY: value where the key name screams secret
    (re.compile(r'(?im)^(\s*\S*(?:PASSWORD|SECRET|TOKEN|API_KEY|PRIVATE_KEY)\S*\s*[=:]\s*)(\S+)'),
     r'\1[REDACTED]'),

    # ── Added 2026-07-23 after a 1,800-case benchmark (scripts/prompt-guard/bench.py) measured
    # recall at 16.7% on credential formats this list had never been told about. Every shape
    # below was a MEASURED miss, not a guess. Keep in sync with scripts/secret-scan.sh.

    # PEM private keys. Present in the commit tripwire since forever, ABSENT here — the same
    # drift the 2026-07-21 audit caught for Google/Slack, missed again for the highest-value
    # secret shape there is. Benchmark recall on PEM was 0% on merit.
    (re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----'), '[REDACTED:priv-key]'),

    # Prefixed provider tokens. Deliberately prefix-anchored (not entropy-based) to keep the
    # false-positive rate at zero — a random 40-char string is indistinguishable from a git SHA.
    (re.compile(r'\b[sr]k_(?:live|test)_[A-Za-z0-9]{16,}'), '[REDACTED:vendor-key]'),
    (re.compile(r'\bgh[opsur]_[A-Za-z0-9]{20,}'), '[REDACTED:vcs-token]'),
    (re.compile(r'\bgithub_pat_[A-Za-z0-9_]{30,}'), '[REDACTED:vcs-token]'),
    (re.compile(r'\bglpat-[A-Za-z0-9_-]{16,}'), '[REDACTED:vcs-token]'),
    (re.compile(r'\b(?:npm_|dop_v1_|shpat_|hf_|lin_api_|sq0atp-)[A-Za-z0-9_-]{20,}'),
     '[REDACTED:vendor-key]'),
    (re.compile(r'\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{20,}'), '[REDACTED:vendor-key]'),
    (re.compile(r'\bkey-[0-9a-f]{32}\b'), '[REDACTED:vendor-key]'),        # Mailgun
    (re.compile(r'\bAC[0-9a-f]{32}\b'), '[REDACTED:vendor-key]'),          # Twilio SID (case-
    # sensitive AC on purpose: a lowercase 40-hex git SHA must not match)
    (re.compile(r'\b\d{8,10}:[A-Za-z0-9_-]{30,}'), '[REDACTED:bot-token]'),  # Telegram

    # Authorization headers — the value is opaque, but the header name gives certainty.
    (re.compile(r'\b(Authorization\s*:\s*)(?:Bearer|Basic)\s+[A-Za-z0-9+/=._~-]{20,}',
                re.IGNORECASE), r'\1[REDACTED]'),

    # KEY=value ANYWHERE on a line, not only at its start. The anchored rule above missed
    # "here is the credential API_KEY=... for staging" — measured, not hypothesised. Requires a
    # substantial value so prose like "the API_KEY= placeholder" is not swallowed.
    (re.compile(r'(?i)\b(\S*(?:PASSWORD|SECRET|TOKEN|API_KEY|PRIVATE_KEY)\S*\s*[=:]\s*)([^\s"\']{8,})'),
     r'\1[REDACTED]'),

    # ── Round 2 of the same benchmark. Three further measured misses, each fixed with a
    # LOW-FALSE-POSITIVE rule. The remaining misses (a bare 32-hex string, a 40-char opaque
    # token, a password typed from memory) are deliberately NOT chased: they are
    # indistinguishable from an MD5 digest, a git SHA and an ordinary word respectively, so any
    # rule catching them would fire constantly on innocent text — and a guard that cries wolf
    # gets bypassed, which is worse than no guard (the rubber-stamp and containment design notes, the rubber-stamp rule).

    # "my password is <value>" spoken in prose. The value must contain a digit or symbol, so
    # "the password is required" and "the password is wrong" do NOT match — verified by
    # negative cases in bench.py.
    (re.compile(r'(?i)\b(pass(?:word|phrase|code)|pin)(\s*(?:is|=|:)\s*)["\']?'
                r'(?=\S*[0-9!@#$%^&*_+=~?.-])(\S{6,})'), r'\1\2[REDACTED]'),

    # Three-segment base64url tokens that are NOT JWTs (Discord-style bot tokens). Segment
    # lengths are long enough that dotted filenames and version strings cannot match.
    (re.compile(r'\b[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{25,}\b'),
     '[REDACTED:bot-token]'),

    # Azure-style client secrets: a tilde mid-token followed by a long tail. `~` is rare in
    # prose and in paths the tail is short, so requiring 25+ trailing chars keeps this tight.
    (re.compile(r'\b[A-Za-z0-9._-]{2,}~[A-Za-z0-9._~-]{25,}\b'), '[REDACTED:vendor-key]'),
]

# Personal-data SHAPES (PII) — applied ONLY when pii=True (config.SCRUB_PII). Reliable,
# low-false-positive shapes only: emails + North-American phone numbers. We deliberately do
# NOT redact names (needs NER — error-prone, would corrupt training data). Labels stay neutral.
PII_PATTERNS = [
    (re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}'), '[REDACTED:em]'),
    # NA 10-digit phone: optional +1, optional (), space/dot/dash separators. Errs toward
    # redaction — may catch a stray 10-digit run; acceptable for a PII scrub.
    # UUIDs are MASKED before this runs (see _UUID_RE in scrub()), because a v4 UUID reliably
    # contains a 10-digit run and this corpus is full of them: session ids, message ids, tool
    # ids. Found 2026-08-06 by the two-cell check on the first real cloud capture — the
    # session id c5ec85b7-170a-46ba-b42a-5455024398cd was being read as a phone number.
    # A false positive in a scrubber is not harmless: it corrupts the corpus (a redacted
    # session id breaks traceability back to the source transcript) and it inflates the
    # redaction count, which is the number a human uses to judge whether scrubbing worked.
    (re.compile(r'(?<!\d)(?:\+?1[\s.\-]?)?\(?\d{3}\)?[\s.\-]?\d{3}[\s.\-]?\d{4}(?!\d)'), '[REDACTED:tel]'),
]

# Config-key names that are NOT secret (host/port/user/name/url) — skipped by the
# known-value scrub so we don't redact harmless connection metadata. Generic defaults;
# extend with your own non-secret config key names.
NON_SECRET_KEYS = {
    "DB_HOST", "DB_PORT", "DB_USER", "DB_NAME", "DB_URL",
    "HOST", "PORT", "USER", "NAME", "URL", "REGION", "ENV",
}


def known_secret_values(secret_files) -> list[str]:
    """Pull the actual secret values out of the repo's secret files for exact-match scrubbing.

    secret_files: an iterable of paths (see config.SECRET_SOURCE_FILES). Missing files
    are skipped. Returns the values longest-first so substrings don't pre-empt longer hits.
    """
    values: list[str] = []
    for f in secret_files:
        p = Path(f)
        if not p.exists():
            continue
        for line in p.read_text(errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or line.startswith("//"):
                continue
            m = re.match(r'^([A-Za-z0-9_]+)\s*[=:]\s*(.+)$', line)
            if not m:
                continue
            name, val = m.group(1), m.group(2).strip().strip('"').strip("'")
            # Skip obvious non-secrets, too-short values, and placeholders.
            if name in NON_SECRET_KEYS or len(val) < 6 or val.startswith("[") or "YOUR" in val:
                continue
            values.append(val)
    return sorted(set(values), key=len, reverse=True)  # longest first


# UUID-shaped tokens are identifiers, never secrets, and they defeat digit-run heuristics.
_UUID_RE = re.compile(r'\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b')


def scrub(text: str, known_values: list[str] | None = None, pii: bool = False) -> tuple[str, int]:
    """Return (scrubbed_text, redaction_count). Set pii=True to also redact emails/phones.

    UUIDs are masked for the duration of the PII pass and restored afterwards, so an
    identifier can never be mistaken for a phone number. Masking rather than loosening the
    phone pattern keeps full PII recall: a real number written right after a hyphen is still
    caught, which a lookbehind fix would have silently given up.
    """
    n = 0
    if known_values:
        for val in known_values:
            if val and val in text:
                text = text.replace(val, "[REDACTED]")
                n += 1
    for pat, repl in PATTERNS:
        text, c = pat.subn(repl, text)
        n += c
    if pii:
        uuids: list[str] = []

        def _stash(m):
            uuids.append(m.group(0))
            return f"\x00UUID{len(uuids) - 1}\x00"

        text = _UUID_RE.sub(_stash, text)
        for pat, repl in PII_PATTERNS:
            text, c = pat.subn(repl, text)
            n += c
        for i, u in enumerate(uuids):
            text = text.replace(f"\x00UUID{i}\x00", u)
    return text, n


if __name__ == "__main__":
    # NOTE: all values below are FAKE test fixtures — never put a real secret here.
    fake_known = "FAKEpw_Abc123Xyz!"
    sample = ("key acme_publishable_ABC123def456 and acme_secret_XYZ789ghi\n"
              f"SOME_DB_PASSWORD={fake_known}\n"
              "postgres://dbuser:hunter2pass@db.example.com:5432/appdb\n"
              "token eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.payloadpart.signaturepart\n"
              "call me at 514-555-0123 or fake.user@example.com\n"
              "normal text about a 'password reset' flow should survive fine")
    out, count = scrub(sample, [fake_known], pii=True)
    print(out)
    print(f"\nredactions: {count}")

    # Self-test (used by CI): the secrets/PII above MUST be gone; harmless text MUST survive.
    must_be_gone = [fake_known, "hunter2pass", "signaturepart",
                    "fake.user@example.com", "514-555-0123",
                    "acme_secret_XYZ789ghi"]
    leaked = [s for s in must_be_gone if s in out]
    if leaked:
        raise SystemExit(f"SCRUB SELF-TEST FAILED — leaked: {leaked}")
    if "password reset" not in out:
        raise SystemExit("SCRUB SELF-TEST FAILED — over-redacted harmless text")
    print("scrub self-test: PASS")
