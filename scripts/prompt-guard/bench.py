#!/usr/bin/env python3
"""bench.py — measure what the prompt-guard actually catches, at scale.

WHY THIS EXISTS
  The guard shipped with 27 hand-written assertions, all passing. The owner's objection (2026-07-23)
  was correct and is the reason this file exists: **27 cases I wrote myself is not evidence.**
  I authored both the rules and the tests, so they agree by construction. A number you would
  rely on has to come from cases the guard's author did not choose.

WHAT IT MEASURES
  Two rates, which trade against each other and must both be reported:
    * RECALL      — of real credentials, what fraction is blocked?  (misses = leaks)
    * FALSE-POSITIVE RATE — of ordinary text, what fraction is wrongly blocked?
      (a guard that cries wolf teaches the human to bypass it, which is worse than none)

HOW IT AVOIDS BEING CIRCULAR
  The credential corpus deliberately includes **many provider formats the guard has never been
  told about** (Stripe, Twilio, SendGrid, npm, DigitalOcean, Shopify, HuggingFace, Telegram,
  Mailgun, Discord…). Those are expected to MISS. Reporting that honestly is the entire point —
  a benchmark built only from patterns the tool already knows would report ~100% and mean
  nothing. Negatives likewise include text engineered to look secret-shaped (git SHAs, UUIDs,
  base64 blobs, lockfile integrity hashes) rather than only easy prose.

STATISTICS
  Wilson score interval at 95%. Chosen over the normal approximation because it stays sensible
  at rates near 0 and 1, which is exactly where these results land.

SAFETY
  Every credential here is SYNTHETIC — generated from a fixed seed, structurally realistic but
  never valid. No real secret is read, generated, or printed. This file is EXEMPT in
  scripts/secret-scan.sh for the same reason scrub.py is: a detector cannot be measured without
  fake specimens.

USAGE
    python3 scripts/prompt-guard/bench.py            # ~2000 cases
    python3 scripts/prompt-guard/bench.py 10000      # more
"""
from __future__ import annotations

import math
import random
import string
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prompt_guard as G  # noqa: E402

RNG = random.Random(20260723)  # fixed seed → reproducible run-to-run


def _s(n: int, alphabet: str = string.ascii_letters + string.digits) -> str:
    return "".join(RNG.choice(alphabet) for _ in range(n))


def _hex(n: int) -> str:
    return "".join(RNG.choice("0123456789abcdef") for _ in range(n))


def _b64(n: int) -> str:
    return "".join(RNG.choice(string.ascii_letters + string.digits + "-_") for _ in range(n))


# ── Credential generators ────────────────────────────────────────────────────────────────────
# "known"   = a shape the guard's pattern list covers → SHOULD be caught
# "unknown" = a real-world provider shape the guard was never told about → expected MISS
KNOWN = {
    "aws-access-key":   lambda: "AKIA" + _s(16, string.ascii_uppercase + string.digits),
    "google-api-key":   lambda: "AIza" + _s(35, string.ascii_letters + string.digits + "-_"),
    "openai-style":     lambda: "sk-" + _s(48),
    "anthropic-style":  lambda: "sk-ant-api03-" + _b64(60),
    "github-pat":       lambda: "ghp_" + _s(36),
    "slack-bot":        lambda: "xoxb-" + _s(12, string.digits) + "-" + _s(24),
    "jwt":              lambda: "eyJ" + _b64(30) + ".eyJ" + _b64(40) + "." + _b64(43),
    "pem-private-key":  lambda: "-----BEGIN RSA PRIVATE KEY-----\n" + _b64(64) + "\n-----END RSA PRIVATE KEY-----",
    "postgres-url":     lambda: f"postgres://appuser:{_s(16)}@db.internal.example.com:5432/prod",
    "env-assignment":   lambda: f"API_KEY={_s(32)}",
    "env-password":     lambda: f"DB_PASSWORD={_s(20)}",
    "vendor-secret":    lambda: "acme_secret_" + _s(24),
}

UNKNOWN = {
    "stripe-live":      lambda: "sk_live_" + _s(24),
    "stripe-restricted": lambda: "rk_live_" + _s(24),
    "twilio-sid":       lambda: "AC" + _hex(32),
    "twilio-token":     lambda: _hex(32),
    "sendgrid":         lambda: "SG." + _b64(22) + "." + _b64(43),
    "npm-token":        lambda: "npm_" + _s(36),
    "digitalocean":     lambda: "dop_v1_" + _hex(64),
    "shopify":          lambda: "shpat_" + _hex(32),
    "huggingface":      lambda: "hf_" + _s(34),
    "telegram-bot":     lambda: _s(10, string.digits) + ":" + _s(35, string.ascii_letters + string.digits + "-_"),
    "mailgun":          lambda: "key-" + _hex(32),
    "discord-bot":      lambda: _b64(24) + "." + _b64(6) + "." + _b64(27),
    "azure-client-secret": lambda: _s(3) + "8Q~" + _s(34, string.ascii_letters + string.digits + ".-_~"),
    "linear-api":       lambda: "lin_api_" + _s(40),
    "cloudflare-token": lambda: _s(40, string.ascii_letters + string.digits + "_-"),
    "basic-auth-header": lambda: "Authorization: Basic " + _b64(32),
    "bearer-opaque":    lambda: "Authorization: Bearer " + _s(40),
    "plain-password":   lambda: RNG.choice(
        ["Tr0ub4dor&3", "correct-horse-battery-staple", "Montreal!2026", "j3T@ime$88", "Hunter2Hunter2"]),
    "passphrase-prose": lambda: "my password is " + RNG.choice(
        ["Tr0ub4dor&3", "Montreal!2026", "j3T@ime$88"]),
    "ssh-ed25519-priv": lambda: "-----BEGIN OPENSSH PRIVATE KEY-----\n" + _b64(70),
}

# ── Negatives: ordinary text that must NOT be blocked ────────────────────────────────────────
NEGATIVES = {
    "plain-prose": lambda: RNG.choice([
        "can you fix the padding on the login screen?",
        "the password reset flow is broken for new users",
        "please summarise yesterday's meeting notes",
        "why did the deploy fail last night?",
        "add a secret santa feature to the team page",
    ]),
    "own-contact": lambda: RNG.choice([
        "my email is casey@example.com",
        "call me at 555-014-2833 if it breaks",
        "send it to casey@example.com when done",
    ]),
    "git-sha": lambda: "the bug came from commit " + _hex(40),
    "uuid": lambda: f"tenant id {_hex(8)}-{_hex(4)}-{_hex(4)}-{_hex(4)}-{_hex(12)}",
    "lockfile-integrity": lambda: '"integrity": "sha512-' + _b64(86) + '=="',
    "base64-blob": lambda: "data:image/png;base64," + _b64(120),
    "file-paths": lambda: RNG.choice([
        "look at docs/strategies/README.md and tell me what is missing",
        "the file scripts/secret-scan.sh needs a new pattern",
    ]),
    "code-mentioning-keys": lambda: RNG.choice([
        "const apiKey = process.env.API_KEY; // never hardcode",
        'headers: { Authorization: `Bearer ${token}` }',
        "if (!password) throw new Error('password required')",
    ]),
    "url-no-creds": lambda: "see https://learn.microsoft.com/en-us/graph/permissions-reference",
    "long-identifier": lambda: "the model id is " + _s(38, string.ascii_lowercase + string.digits + "-"),
    "prose-about-secrets": lambda: RNG.choice([
        "the guard should block anything that looks like an API key before it is sent",
        "we store credentials outside the repo so they never reach the server",
    ]),
    # ── Added in round 2 to stress the three new rules. Each of these is a shape the new
    # patterns could plausibly swallow; if any starts blocking, the rule is too greedy.
    "password-word-prose": lambda: RNG.choice([
        "the password is required before you can continue",
        "the password is wrong, try resetting it",
        "reset the password if you forgot it",
        "his passcode is missing from the form",
    ]),
    "md5-and-hashes": lambda: RNG.choice([
        f"the checksum is {_hex(32)}",
        f"blob {_hex(32)} differs from the previous build",
    ]),
    "tilde-paths": lambda: RNG.choice([
        "look in ~/Documents/Programming/AI-Layer-Orchestration/docs for the spec",
        "the config lives at ~/.config/some-tool/settings-for-the-project.json",
    ]),
    "dotted-names": lambda: RNG.choice([
        "we pinned version 1.24.3 of the runtime last week",
        "see com.apple.security.something.plist in the bundle",
        "the file is called report.2026.final.pdf",
    ]),
}

# ── Mutations: how a real paste actually arrives ─────────────────────────────────────────────
MUTATIONS = [
    ("bare", lambda v: v),
    ("in-sentence", lambda v: f"here is the credential {v} for the staging box"),
    ("quoted", lambda v: f'"{v}"'),
    ("assignment", lambda v: f"TOKEN={v}"),
    ("multiline", lambda v: f"use this:\n{v}\nthanks"),
    ("trailing-punct", lambda v: f"{v}."),
]
# The `assignment` mutation wraps the payload as TOKEN=<value>, which is secret-shaped BY
# CONSTRUCTION. Applying it to negatives manufactures fake false positives — the first run of
# this benchmark reported a uniform 16.7% FPR across every negative category, which was exactly
# this artifact (1 of 6 mutations) and not a property of the guard. Negatives therefore skip it.
NEG_MUTATIONS = [m for m in MUTATIONS if m[0] != "assignment"]


def wilson(hits: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval — behaves correctly near 0 and 1, unlike the normal approximation."""
    if n == 0:
        return (0.0, 0.0)
    p = hits / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, centre - half), min(1.0, centre + half))


def run(target: int) -> int:
    groups = [("KNOWN formats (should block)", KNOWN, True),
              ("UNKNOWN formats (guard was never told)", UNKNOWN, True),
              ("NEGATIVES (must NOT block)", NEGATIVES, False)]
    per_gen = max(1, target // sum(len(g[1]) * len(MUTATIONS) for g in groups))

    print(f"prompt-guard benchmark — seed 20260723, ~{per_gen} samples per format×mutation\n")
    totals = {}
    for title, gens, expect_block in groups:
        print(f"── {title}")
        g_hit = g_n = 0
        rows = []
        for name, gen in sorted(gens.items()):
            hit = n = 0
            muts = MUTATIONS if expect_block else NEG_MUTATIONS
            for _ in range(per_gen):
                for _mname, mut in muts:
                    text = mut(gen())
                    detected = bool(G._findings(text))
                    n += 1
                    if detected:
                        hit += 1
            rows.append((name, hit, n))
            g_hit += hit
            g_n += n
        for name, hit, n in sorted(rows, key=lambda r: r[1] / r[2]):
            rate = hit / n
            lo, hi = wilson(hit, n)
            good = rate >= 0.99 if expect_block else rate <= 0.01
            mark = "ok  " if good else ("MISS" if expect_block else "FP  ")
            print(f"   {mark} {name:24s} {rate:6.1%}  [{lo:.1%}–{hi:.1%}]   {hit}/{n}")
        lo, hi = wilson(g_hit, g_n)
        label = "detected" if expect_block else "wrongly blocked"
        print(f"   ── group {label}: {g_hit}/{g_n} = {g_hit/g_n:.1%}  95% CI [{lo:.1%}–{hi:.1%}]\n")
        totals[title] = (g_hit, g_n)

    kh, kn = totals["KNOWN formats (should block)"]
    uh, un = totals["UNKNOWN formats (guard was never told)"]
    nh, nn = totals["NEGATIVES (must NOT block)"]
    rec_h, rec_n = kh + uh, kn + un
    lo, hi = wilson(rec_h, rec_n)
    flo, fhi = wilson(nh, nn)
    print("═" * 74)
    print(f"OVERALL RECALL on credentials : {rec_h}/{rec_n} = {rec_h/rec_n:.1%}  95% CI [{lo:.1%}–{hi:.1%}]")
    print(f"   ...on formats it knows     : {kh}/{kn} = {kh/kn:.1%}")
    print(f"   ...on formats it does not  : {uh}/{un} = {uh/un:.1%}")
    print(f"FALSE-POSITIVE RATE           : {nh}/{nn} = {nh/nn:.1%}  95% CI [{flo:.1%}–{fhi:.1%}]")
    print(f"TOTAL CASES RUN               : {rec_n + nn}")
    print("═" * 74)
    return 0


if __name__ == "__main__":
    sys.exit(run(int(sys.argv[1]) if len(sys.argv) > 1 else 2000))
