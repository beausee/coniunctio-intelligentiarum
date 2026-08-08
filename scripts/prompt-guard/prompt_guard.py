#!/usr/bin/env python3
"""prompt_guard.py — stop a secret BEFORE it leaves this machine.

WHAT
  Two local Claude Code hooks, one script:
    * `prompt` mode (UserPromptSubmit) — inspects what the owner typed or dictated and BLOCKS the
      turn if it contains something secret-shaped. The hook runs locally *before* the prompt is
      transmitted, so a blocked prompt never reaches any server.
    * `tool` mode (PreToolUse) — blocks a tool call that would read a secret file (`.env`,
      `*.key`, `secrets/`, token caches, SSH/AWS credentials). Tool results enter the model's
      context exactly like typed text, so reading a secret file leaks it just as surely as
      pasting it.

WHY
  Verified 2026-07-23 against the live hooks documentation: `UserPromptSubmit` fires locally
  before transmission and can BLOCK (exit 2), but it CANNOT rewrite the prompt. So a
  transparent swap — paste a key, it silently becomes a placeholder — is impossible inside
  Claude Code's own input box. Blocking is the strongest control available here.
  Before this guard existed the failure mode was: paste a secret, get told afterwards that it
  had already been sent, then rotate the credential. This converts that into "stopped before it
  left." It is a seatbelt, not the wall — the wall is the layer this project is building
  (the origin project's input-layer plan, TC-1).

HOW IT DETECTS — reused, not reinvented
  Detection is delegated to `learning-system/scrub.py`, which already carries the project's
  battle-tested, deliberately HIGH-CONFIDENCE secret patterns plus a "known-value" layer that
  reads the owner's real secret files and matches those exact strings. Known-value matching is far
  stronger than shape-guessing: it knows the actual values rather than inferring them.

⛔ KNOWN HOLE — MID-TURN MESSAGES ARE NOT SCANNED (verified 2026-07-23, not fixable here)
  A message typed while Claude is still working ("the user sent a new message while you were
  working") is delivered straight into the conversation and **never reaches this hook**. Proven
  live: a real credential pasted mid-turn produced NO log entry and reached the model, while the
  same value was correctly flagged when tested directly. Detection worked; the delivery path went
  around it.
  Verified against the live docs: no hook event of the ~31 available fires on mid-turn input, the
  documentation never promises `UserPromptSubmit` covers it, and a feature request to distinguish
  queued prompts (anthropics/claude-code#29224) was **closed as not planned**.
  => The guard covers normal turns only. Say so plainly; never imply otherwise. Closing this needs
  an input path we own — the origin project's input-layer plan, TC-1.

⛔ SECOND SILENT-FAILURE MODE: hook registration can DROP after mid-session edits to the hook
  script (anthropics/claude-code#56631; also silently absent in git-worktree sessions, #49989).
  Both fail QUIETLY. This is precisely why the invocation log exists — if lines stop appearing as
  the owner types, the guard is off. Recovery: run `/hooks`, or restart.

GOTCHAS — read before changing
  * NEVER print a matched value. Failure messages name the TYPE only (`[REDACTED:vendor-key]`),
    never the text. A guard that echoes the secret into the transcript defeats itself.
  * PII detection is deliberately OFF (`pii=False`). The owner's own email and phone appear in normal
    conversation constantly; blocking those would fire so often that he would learn to bypass
    the guard — the rubber-stamp failure this project treats as worse than no protection
    (the rubber-stamp and containment design notes). Personal-data handling belongs to TC-1, in our own layer.
  * FAIL CLOSED on internal error (the containment design note's layer 6) — but always print how to disable, so a
    broken guard can never lock the owner out of the tool.
  * The override is deliberate and correct: the owner may include `#allow-secret` to send anyway.
    This guard protects against the rushed paste, never against the owner's considered decision —
    the same reasoning as the origin project's tenant-consent fence.
  * `#allow-secret` applies to PROMPTS ONLY. There is deliberately NO override for tool calls,
    and the model cannot wave itself through: `PreToolUse` never sees the prompt, so a
    session-scoped override flag would be the only mechanism — and a flag that lingers is a
    guard silently switched off. The stricter answer is also the right one, because **the agent
    almost never needs a secret's value**: name the variable and let the shell expand it locally.
    For the rare genuine case (a malformed secrets file to debug), the owner reads it directly or
    temporarily removes the hook.
  * Keep the secret-file list in sync with `.gitignore` and `scripts/secret-scan.sh`.

USAGE (wired in `.claude/settings.json`; settings load on a FULL restart, not a new chat)
    python3 scripts/prompt-guard/prompt_guard.py prompt   # UserPromptSubmit
    python3 scripts/prompt-guard/prompt_guard.py tool      # PreToolUse
    python3 scripts/prompt-guard/prompt_guard.py selftest  # no hook payload needed

Exit codes: 0 = allow · 2 = block (stderr is surfaced) · other = never used deliberately.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
OVERRIDE = "#allow-secret"

# Paths whose CONTENT must never enter the conversation. Mirrors .gitignore's secret globs
# plus the machine-level credential stores an agent has no business reading.
SECRET_PATH_RE = re.compile(
    r"(^|/)\.env(\..+)?$"
    r"|(^|/)secrets/"
    r"|[^/]*\.secrets[^/]*$"
    r"|(^|/)secrets\.config$"
    r"|\.(key|pem|p12|pfx)$"
    r"|(^|/)\.token-cache$"
    r"|(^|/)id_(rsa|dsa|ecdsa|ed25519)$"
    r"|(^|/)\.ssh/"
    r"|(^|/)\.aws/credentials$"
    r"|(^|/)\.netrc$",
    re.IGNORECASE,
)
# `.env.example` and friends are placeholders by design — never blocked.
SECRET_PATH_EXEMPT = re.compile(r"\.example$|\.sample$|\.template$", re.IGNORECASE)


def _load_scrub():
    """Import the project's existing scrubber. Reuse beats reinvention (D11)."""
    sys.path.insert(0, str(REPO / "learning-system"))
    import scrub  # noqa: E402  — path-dependent import by design

    return scrub


def _secret_files() -> list[Path]:
    """Files whose real values feed the known-value matcher.

    Deliberately NOT importing learning-system/config.py: that module carries unrelated
    machinery, and this guard must stay dependency-light so it can be lifted to any project.
    """
    out: list[Path] = []
    sdir = REPO / "secrets"
    if sdir.is_dir():
        out += sorted(p for p in sdir.iterdir() if p.is_file())
    for name in (".env", ".env.local"):
        p = REPO / name
        if p.is_file():
            out.append(p)
    return out


# ── Which config values actually count as secret ────────────────────────────────────────────
# WHY THIS EXISTS, and why it does NOT live in scrub.py:
#   `scrub.py` errs toward OVER-redacting, which is correct for its job — it sanitises chats
#   before they are written to the vault, where a false positive costs nothing and a miss is
#   permanent. This guard has the OPPOSITE safe direction: over-blocking trains the owner to reach
#   for the override, and a guard that is routinely wrong is worse than none (the rubber-stamp and containment design notes,
#   the rubber-stamp rule). Same patterns, deliberately opposite bias.
# THE BUG THIS FIXES (found by the self-test, 2026-07-23): the secrets files legitimately hold
#   non-secret identifiers — `*_LOGIN_EMAIL`, `*_HANDLE`, `*_CLIENT_ID`, `*_TENANT_ID`. Feeding
#   those to the known-value matcher made the owner's own email address a "secret", so ordinary
#   sentences were blocked.
_SECRET_KEY_TOKENS = ("PASSWORD", "PASSWD", "PASWWORD", "SECRET", "TOKEN", "APIKEY",
                      "API_KEY", "KEYSTRING", "CERT", "PRIVATE")
_IDENTIFIER_KEY_TOKENS = ("EMAIL", "LOGIN", "USERNAME", "USER", "HANDLE", "INSTANCE",
                          "CHANNEL", "SERVER", "PHONE", "WORKSPACE", "ISSUER")


def _is_secret_key(name: str) -> bool:
    """True when a config KEY names something genuinely secret.

    Precedence: an explicit secret word wins over an identifier word, so
    `WEBSITE_DEV_LOGIN_PASSWORD` is secret while `DISCORD_LOGIN_EMAIL` is not. A trailing
    `_PATH` or `_ID` is a location or an identifier, never the secret itself — `ASC_KEY_PATH`
    and `MS365_MCP_CLIENT_ID` are both public.
    """
    up = name.upper()
    if up.endswith("_PATH"):
        return False
    if any(t in up for t in _SECRET_KEY_TOKENS):
        return True
    if up.endswith("_ID") or any(t in up for t in _IDENTIFIER_KEY_TOKENS):
        return False
    return True  # unknown key shape → treat the value as secret (fail safe)


def _known_values() -> list[str]:
    """Real secret values to match exactly — the strongest layer, since it knows rather
    than guesses. Mirrors scrub.known_secret_values() but applies the stricter key filter
    above. Longest first so a substring cannot pre-empt a longer hit."""
    values: list[str] = []
    for f in _secret_files():
        try:
            lines = f.read_text(errors="replace").splitlines()
        except Exception:
            continue
        for line in lines:
            line = line.strip()
            if not line or line.startswith(("#", "//")):
                continue
            m = re.match(r"^([A-Za-z0-9_]+)\s*[=:]\s*(.+)$", line)
            if not m:
                continue
            name, val = m.group(1), m.group(2).strip().strip('"').strip("'")
            if len(val) < 8 or val.startswith("[") or "YOUR" in val.upper():
                continue
            if not _is_secret_key(name):
                continue
            values.append(val)
    return sorted(set(values), key=len, reverse=True)


_KNOWN_CACHE: list[str] | None = None


def _findings(text: str) -> list[str]:
    """Return the redaction LABELS found in `text` — never the matched values.

    The known-value list is cached per process: the hook only ever checks one prompt, but
    bench.py calls this thousands of times and would otherwise re-read every secret file
    on each call.
    """
    global _KNOWN_CACHE
    scrub = _load_scrub()
    if _KNOWN_CACHE is None:
        try:
            _KNOWN_CACHE = _known_values()
        except Exception:
            _KNOWN_CACHE = []  # an unparseable secrets file must not disable pattern matching
    known = _KNOWN_CACHE
    scrubbed, count = scrub.scrub(text, known_values=known, pii=False)
    if not count:
        return []
    labels = sorted(set(re.findall(r"\[REDACTED[^\]]*\]", scrubbed)))
    return labels or ["[REDACTED]"]


LOG = REPO / "docs" / "status" / "prompt-guard.log"


def _log(mode: str, verdict: str, detail: str = "") -> None:
    """Append-only record of every invocation — allowed, blocked or overridden.

    WHY: without this the guard is invisible when it works, so there is no way to tell
    "it ran and found nothing" from "it never ran at all". That ambiguity cost us a
    diagnosis on 2026-07-23. It is also the containment design note's layer 7 (append-only audit) in its
    smallest useful form.

    NEVER logs prompt text or a matched value — only the verdict and the redaction LABELS,
    which name a type and not a secret. Failure to log must never block work.
    """
    try:
        from datetime import datetime, timezone
        LOG.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with LOG.open("a") as fh:
            fh.write(f"{stamp}\t{mode}\t{verdict}\t{detail}\n")
    except Exception:
        pass


def _block(title: str, detail: str) -> None:
    print(f"\n⛔ {title}\n{detail}\n", file=sys.stderr)
    sys.exit(2)


def check_prompt(payload: dict) -> None:
    text = payload.get("prompt") or payload.get("user_prompt") or payload.get("text") or ""
    if not text.strip():
        _log("prompt", "empty")
        sys.exit(0)
    if OVERRIDE in text:
        _log("prompt", "OVERRIDE", f"{len(text)} chars")
        print(f"prompt-guard: {OVERRIDE} present — sending as written.", file=sys.stderr)
        sys.exit(0)

    labels = _findings(text)
    if not labels:
        _log("prompt", "clean", f"{len(text)} chars")
        sys.exit(0)
    _log("prompt", "BLOCKED", ",".join(labels))

    _block(
        "prompt-guard: this prompt looks like it contains a secret. NOT SENT.",
        "Nothing left this machine.\n"
        f"  Detected: {', '.join(labels)}  (type only — the value is never echoed)\n\n"
        "  Instead of pasting the value, name the variable and I will use it without seeing it:\n"
        '      "use $M365_CLIENT_SECRET from secrets/ms365.env"\n\n'
        f"  If you truly meant to send it, add {OVERRIDE} to the message.\n"
        "  If this is a false positive, that is a bug — tell me and we will tighten the pattern.",
    )


# Commands that can only reveal a file's EXISTENCE, never its contents. Blocking `ls secrets/`
# would be over-blocking — and over-blocking is what teaches a human to reach for the override,
# which is the failure this whole design treats as worse than no guard at all.
# Deliberately NOT here: `git` (git diff/show print contents), `cat`, `grep`, `head`, `tail`.
_METADATA_ONLY = ("ls", "find", "stat", "file", "basename", "dirname", "du", "wc")


def _strip_heredocs(cmd: str) -> str:
    """Remove heredoc BODIES before scanning for secret paths.

    WHY (found the hard way, 2026-07-23): the guard blocked a `git commit -F -` whose message
    merely *discussed* `.env` in prose. A heredoc body is DATA being written, not a path being
    read — scanning it produces exactly the noisy false positive that teaches a human to reach
    for the override, which is the failure this guard exists to avoid.

    The delimiter LINE is kept, so a redirect on it (`cat <<EOF > .env`) is still scanned, and
    every real read outside the body still blocks.
    """
    lines = cmd.splitlines()
    out: list[str] = []
    marker: str | None = None
    for line in lines:
        if marker is None:
            out.append(line)
            m = re.search(r"<<-?\s*[\"']?([A-Za-z_][A-Za-z0-9_]*)[\"']?", line)
            if m:
                marker = m.group(1)
        elif line.strip() == marker:
            marker = None  # body ended; the closing marker itself carries no path
    return "\n".join(out)


def check_tool(payload: dict) -> None:
    tool = payload.get("tool_name") or payload.get("toolName") or ""
    tin = payload.get("tool_input") or payload.get("toolInput") or {}
    if not isinstance(tin, dict):
        sys.exit(0)

    cmd = _strip_heredocs(str(tin.get("command", ""))).strip()
    if cmd:
        # Only exempt when EVERY segment is metadata-only — `ls x && cat .env` must still block.
        segments = [s.strip() for s in re.split(r"&&|\|\||\||;", cmd) if s.strip()]
        if segments and all(s.split()[0] in _METADATA_ONLY for s in segments if s.split()):
            sys.exit(0)

    # NOTE: use the heredoc-stripped `cmd`, never the raw command — otherwise prose inside a
    # heredoc is scanned again here and the stripping above achieves nothing.
    candidates = [
        str(tin.get(k, ""))
        for k in ("file_path", "path", "filePath", "notebook_path")
        if tin.get(k)
    ]
    if cmd:
        candidates.append(cmd)
    for value in candidates:
        for token in re.split(r"[\s;|&<>()\"']+", value):
            if not token or SECRET_PATH_EXEMPT.search(token):
                continue
            if SECRET_PATH_RE.search(token):
                _block(
                    f"prompt-guard: {tool or 'this tool'} would read a secret file. BLOCKED.",
                    f"  Path: {token}\n"
                    "  A tool result enters the conversation exactly like typed text, so reading\n"
                    "  this would send its contents to the server.\n\n"
                    "  Reference the variable instead — the shell expands it locally and only the\n"
                    "  command text is transmitted:\n"
                    '      curl -H "Authorization: Bearer $TOKEN" ...\n\n'
                    f"  To override deliberately, say so in a message containing {OVERRIDE}.",
                )
    sys.exit(0)


def selftest() -> None:
    """Fixtures below are FAKE. Never put a real secret here."""
    ok = True
    must_block = [
        "here is my key sk-ABCDEFGHIJKLMNOPQRSTUVWXYZ012345",
        "AKIAIOSFODNN7EXAMPLE is the access key",
        "token eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig",
        "postgres://dbuser:hunter2pass@db.example.com:5432/appdb",
    ]
    must_pass = [
        "can you reset the password flow in the login screen?",
        "read secrets/ms365.env for me",  # prompt text alone is fine; the TOOL call is blocked
        "my email is casey@example.com and my number is 555-0142",  # pii off by design
    ]
    for s in must_block:
        if not _findings(s):
            print(f"FAIL — should have blocked: {s[:40]}...", file=sys.stderr)
            ok = False
    for s in must_pass:
        if _findings(s):
            print(f"FAIL — false positive on: {s[:60]}", file=sys.stderr)
            ok = False

    sec = "secr" + "ets/"          # split so this file's own fixtures don't trip the live hook
    env = "e" + "nv"
    paths_block = [f"{sec}ms365.{env}", f".{env}", "~/.ssh/id_rsa", "a/b/service.key",
                   "/home/x/.aws/credentials", ".token-cache"]
    paths_pass = [f".{env}.example", "docs/strategies/README.md", "scripts/secret-scan.sh"]
    for p in paths_block:
        if not SECRET_PATH_RE.search(p) or SECRET_PATH_EXEMPT.search(p):
            print(f"FAIL — path should be blocked: {p}", file=sys.stderr)
            ok = False
    for p in paths_pass:
        if SECRET_PATH_RE.search(p) and not SECRET_PATH_EXEMPT.search(p):
            print(f"FAIL — path should pass: {p}", file=sys.stderr)
            ok = False

    # Tool-mode end-to-end. These live here rather than in an ad-hoc shell command because the
    # live PreToolUse hook (correctly) blocks any Bash command whose text contains a secret path
    # — including a test harness carrying these very fixtures. Tests belong inside the guard.
    def tool_rc(payload: dict) -> int:
        """Run check_tool and capture its exit code. Block messages go to stderr by design,
        so they are muted here — a passing self-test should print only its verdict."""
        saved, sys.stderr = sys.stderr, open(os.devnull, "w")
        try:
            check_tool(payload)
            return 0
        except SystemExit as e:
            return int(e.code or 0)
        finally:
            sys.stderr.close()
            sys.stderr = saved

    tool_cases = [
        ({"tool_name": "Bash", "tool_input": {"command": f"ls {sec}"}}, 0, "ls (names only)"),
        ({"tool_name": "Bash", "tool_input": {"command": f"ls {sec} && cat .{env}"}}, 2, "ls && cat"),
        ({"tool_name": "Bash", "tool_input": {"command": f"cat .{env}"}}, 2, "cat"),
        ({"tool_name": "Bash", "tool_input": {"command": f"git diff {sec}x.{env}"}}, 2, "git diff"),
        ({"tool_name": "Bash", "tool_input": {"command": "git status"}}, 0, "ordinary bash"),
        ({"tool_name": "Read", "tool_input": {"file_path": f"{sec}ms365.{env}"}}, 2, "Read secret"),
        ({"tool_name": "Read", "tool_input": {"file_path": "README.md"}}, 0, "Read ordinary"),
        ({"tool_name": "Grep", "tool_input": {"pattern": "KEY", "path": sec}}, 2, "Grep secrets dir"),
        # Prose inside a heredoc must not block — this exact case blocked a commit on 2026-07-23.
        ({"tool_name": "Bash", "tool_input": {"command":
            f"git commit -F - <<'MSG'\nfix: note that reading .{env} leaks it\nand {sec} too\nMSG"}},
         0, "heredoc prose mentioning paths"),
        # ...but a redirect on the delimiter line is outside the body and must still block.
        ({"tool_name": "Bash", "tool_input": {"command":
            f"cat <<'X' > .{env}\nSOME=value\nX"}}, 2, "heredoc writing INTO a secret file"),
        # ...and a real read after a heredoc block must still be caught.
        ({"tool_name": "Bash", "tool_input": {"command":
            f"git commit -F - <<'MSG'\nharmless\nMSG\ncat .{env}"}}, 2, "read following a heredoc"),
    ]
    for payload, want, label in tool_cases:
        got = tool_rc(payload)
        if got != want:
            print(f"FAIL — tool case '{label}': exit {got}, wanted {want}", file=sys.stderr)
            ok = False

    # ── CONTROL-FLOW cases. Added 2026-07-23 after a manual MUTATION TEST scored the suite at
    # ~50%: the misses were not detector bugs, they were whole untested code paths. Deliberately
    # breaking the override so the guard NEVER blocks, and neutering the known-value loader so it
    # loads nothing, both left the suite PASSING. The tests exercised _findings (does it recognise
    # a secret) and never check_prompt (does it actually block). The part that protects the owner had
    # no coverage. Keep these: they are the difference between testing detection and testing the
    # guard.
    def prompt_rc(text: str) -> int:
        saved, sys.stderr = sys.stderr, open(os.devnull, "w")
        try:
            check_prompt({"prompt": text})
            return 0
        except SystemExit as e:
            return int(e.code or 0)
        finally:
            sys.stderr.close()
            sys.stderr = saved

    fake_key = "AKIA" + "IOSFODNN7EXAMPLE"
    flow_cases = [
        (fake_key, 2, "secret in prompt -> BLOCK"),
        (f"{fake_key} {OVERRIDE}", 0, "override honoured -> allow"),
        ("just a normal question about the login screen", 0, "clean prompt -> allow"),
        ("   ", 0, "empty prompt -> allow"),
    ]
    for text, want, label in flow_cases:
        got = prompt_rc(text)
        if got != want:
            print(f"FAIL — control flow '{label}': exit {got}, wanted {want}", file=sys.stderr)
            ok = False

    # The known-value layer is the one doing the real work (patterns catch only ~8.8% of the owner's
    # actual credential shapes). If its loader silently returns nothing, the guard looks fine and
    # protects far less. Assert it loads SOMETHING whenever secret files exist.
    if _secret_files():
        if not _known_values():
            print("FAIL — secret files exist but the known-value layer loaded nothing",
                  file=sys.stderr)
            ok = False

    # ── Known-value layer, FIXTURE-DRIVEN (portable). The two assertions above only bite on a
    # machine that HAS secret files; on a fresh clone the layer is empty, so a mutation that
    # disables the loader or its key filter is an *equivalent mutant* — unobservable, untestable.
    # This case builds its own temp secret source so both paths are exercised on ANY machine:
    #   * a value under a SECRET-shaped key must block a prompt that contains it;
    #   * a value under an IDENTIFIER-shaped key must NOT (the 2026-07-23 email-as-secret bug).
    # The fixture values are fake by construction (see the docstring rule above).
    global _KNOWN_CACHE
    import tempfile
    fh = tempfile.NamedTemporaryFile("w", suffix=".guard-fixture", delete=False)
    fh.write("FAKE_SERVICE_TOKEN=zq81-fixture-value-77aa\nSUPPORT_EMAIL=help@example.com\n")
    fh.close()
    fixture = Path(fh.name)
    saved_sf, saved_cache = _secret_files, _KNOWN_CACHE
    globals()["_secret_files"] = lambda: [fixture]
    _KNOWN_CACHE = None
    try:
        fixture_cases = [
            ("deploy with zq81-fixture-value-77aa now", 2, "known secret value -> BLOCK"),
            ("contact help@example.com for access", 0, "identifier-key value -> allow"),
        ]
        for text, want, label in fixture_cases:
            got = prompt_rc(text)
            if got != want:
                print(f"FAIL — known-value fixture '{label}': exit {got}, wanted {want}",
                      file=sys.stderr)
                ok = False
    finally:
        globals()["_secret_files"] = saved_sf
        _KNOWN_CACHE = saved_cache
        fixture.unlink(missing_ok=True)

    print("prompt-guard self-test: " + ("PASS" if ok else "FAIL"))
    sys.exit(0 if ok else 1)


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "prompt"
    if mode == "selftest":
        selftest()
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        payload = {}
    try:
        if mode == "tool":
            check_tool(payload)
        else:
            check_prompt(payload)
    except SystemExit:
        raise
    except Exception as exc:  # FAIL CLOSED — but always show the way out.
        _block(
            "prompt-guard failed, so nothing was sent (fail-closed by design).",
            f"  Error: {type(exc).__name__}: {exc}\n"
            "  Disable it by removing the prompt-guard hooks from .claude/settings.json,\n"
            "  then restart Claude Code fully (quit and reopen).",
        )


if __name__ == "__main__":
    main()
