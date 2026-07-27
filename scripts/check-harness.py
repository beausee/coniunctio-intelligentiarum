#!/usr/bin/env python3
"""
check-harness.py — post-bootstrap consistency check for the agentic template.

WHY THIS EXISTS
  harness adoption fills `[TOKEN]` placeholders across ~15 file types by find-and-replace, and the
  harness keeps two model registries (model-roles.json = canonical, local-models.toml = IDE copy).
  Both are easy to drift — the template's own 0.1.1 release was a "consistency pass" fixing exactly
  this. This script makes the invariant enforceable instead of hoped-for.

WHAT IT CHECKS
  1. No unfilled placeholder tokens remain in the harness files (the ones harness adoption fills)
     or in the harness .py/.sh scripts and the dashboard .mjs. A .py/.sh line may opt out with a
     trailing `# placeholder-ok` comment — reserved for DELIBERATE runtime fallbacks that keep a
     token on purpose.
  2. The two model registries AGREE (local-models.toml model ids match model-roles.json).
  3. RULE-OWNER INTEGRITY — every rule in docs/harness/rule-owners.json still lives at exactly one
     address: its canonical file states it, every pointer resolves, every verbatim excerpt matches,
     every abridged summary declares itself and its canonical count, and no doc carries a hardcoded
     model id. Added 2026-07-25 after the rule-integrity audit; mutation-tested in the canonical
     harness (rule_owners_test).

USAGE
  python3 scripts/check-harness.py            # human report; exit 1 if any issue
  python3 scripts/check-harness.py --json      # machine-readable
  Run it as a HARD step in harness adoption (after filling: expect exit 0) and /ship-check.

NOTE
  On the UNFILLED template itself this exits 1 and lists the remaining tokens — that is correct
  (the template is, by definition, not yet filled). After harness adoption it should exit 0.
  Dependency-free (stdlib only), like the rest of the harness scripts.
"""
from __future__ import annotations
import argparse
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

# Harness files that harness adoption fills, plus the harness .py/.sh scripts (docstrings/comments
# must not carry unfilled tokens either; deliberate runtime fallbacks opt out per line with a
# trailing `# placeholder-ok` — see PLACEHOLDER_OK). Also covers the operational layer:
# docs/status/ docs, the ci-local.sh skeleton ([STACK]/[BUILD_COMMAND]/[TEST_COMMAND] must be
# filled at init), and the dashboard generator (.mjs — its [PROJECT_NAME] const is a fill target).
# Meta files that legitimately TALK ABOUT placeholders (README, CHANGELOG, init-project, this
# script) and OWNER-authored content (docs/planning, docs/decisions) are excluded.
SCAN_GLOBS = [
    "CLAUDE.md", "AGENTS.md", "model-roles.json", "local-models.toml",
    "SECURITY.md", "CONTRIBUTING.md", "ARCHITECTURE.md",
    "docs/harness/**/*.md", "docs/workflows/**/*.md", "docs/status/**/*.md",
    ".claude/agents/**/*.md", ".claude/skills/**/*.md", "local-model-prompts/**/*.md",
    ".claude/commands/**/*.md",
    "scripts/**/*.py", "learning-system/**/*.py", "evals/**/*.py",
    "scripts/*.sh", "scripts/dashboard/**/*.mjs",
]
EXCLUDE_NAMES = {
    "init-project.md",    # defines the tokens; not a fill target
    "check-harness.py",   # this script — its own comments name example tokens
}

# Per-line opt-out for .py/.sh files (`#`-comment languages): a line ENDING with this comment
# keeps its token on purpose (e.g. local_llm.py's "[CODER_MODEL]" safe-fallback return,
# config.py's model_map fallback). Marker must be the end of the line so it can't
# blanket-exempt whole files. NOT honored in .mjs — every token there is a real fill target.
PLACEHOLDER_OK = "# placeholder-ok"
PLACEHOLDER_OK_SUFFIXES = {".py", ".sh"}

# A bracketed ALL-CAPS token like [PROJECT_NAME]. We ignore words that are not real placeholders
# (meta-vocabulary + scrub redaction labels).
TOKEN_RE = re.compile(r"\[([A-Z][A-Z0-9_]{2,})\]")
# Meta-vocabulary + illustrative examples that are NOT init fill-targets:
#   PLACEHOLDER(S)/TOKEN(S)/TEMPLATE — the docs describing the system itself.
#   EXAMPLE_* — sample rows (e.g. the eval-log example model id). REDACTED* — scrub labels.
IGNORE_TOKENS = {"PLACEHOLDER", "PLACEHOLDERS", "TOKEN", "TOKENS", "REDACTED", "TEMPLATE",
                 "EXAMPLE_MODEL_ID",
                 # Markdown link text like [README](README.md) is prose, not a fill target.
                 "README"}


def _iter_files():
    seen = set()
    for pat in SCAN_GLOBS:
        for p in REPO.glob(pat):
            if p.is_file() and p.name not in EXCLUDE_NAMES and p not in seen:
                seen.add(p)
                yield p


def find_placeholders() -> list[tuple[str, int, str]]:
    """Return (relpath, line_no, token) for every unfilled placeholder in the scanned files."""
    hits: list[tuple[str, int, str]] = []
    for p in _iter_files():
        can_opt_out = p.suffix in PLACEHOLDER_OK_SUFFIXES
        for i, line in enumerate(p.read_text(errors="replace").splitlines(), 1):
            if can_opt_out and line.rstrip().endswith(PLACEHOLDER_OK):
                continue  # deliberate runtime fallback (see PLACEHOLDER_OK)
            for m in TOKEN_RE.finditer(line):
                tok = m.group(1)
                if tok.startswith("REDACTED") or tok in IGNORE_TOKENS:
                    continue
                hits.append((str(p.relative_to(REPO)), i, tok))
    return hits


def check_registries() -> list[str]:
    """Compare model-roles.json (canonical) to local-models.toml. Return a list of mismatch msgs.

    Neither file present = the project hasn't adopted local models (e.g. the public artifact,
    which ships model-roles.example.json only) → skipped, not failed — same posture as
    check_rule_owners. ONE present without the other is still a drift error."""
    if not (REPO / "model-roles.json").is_file() and not (REPO / "local-models.toml").is_file():
        return []
    problems: list[str] = []
    try:
        roles = json.loads((REPO / "model-roles.json").read_text())["local"]["models"]
        canonical = {k: v["id"] for k, v in roles.items()}
    except Exception as e:
        return [f"could not read model-roles.json: {e}"]

    toml = (REPO / "local-models.toml").read_text()
    # Parse `model = "..."` under each [model.<name>] block (regex — no tomllib dependency).
    blocks = dict(re.findall(r'\[model\.([\w-]+)\][^\[]*?model\s*=\s*"([^"]+)"', toml, re.DOTALL))

    # The IDE copy maps: local-coder→coder, local-critic→reasoner_plus, local-security→heavy.
    # (The security fallback `reasoner` is intentionally NOT in the .toml — by design.)
    expected = {"local-coder": "coder", "local-critic": "reasoner_plus", "local-security": "heavy"}
    for toml_block, role in expected.items():
        tv = blocks.get(toml_block)
        cv = canonical.get(role)
        if tv is None:
            problems.append(f"local-models.toml missing [model.{toml_block}]")
        elif cv is None:
            problems.append(f"model-roles.json missing local.models.{role}")
        elif tv != cv:
            problems.append(f"registry drift: local-models.toml [{toml_block}].model='{tv}' "
                            f"!= model-roles.json {role}.id='{cv}'")
    return problems


# ─────────────────────────────────────────────────────────────────────────────
# Rule-owner integrity — the generalization of check_registries().
#
# WHY: the 2026-07-25 rule-integrity audit found the same rules restated in up to 19 files with
# no way to tell a definition from a pointer, and seven stale mirrors of the role→model map — in
# a repo where the canonical file BOTH self-declared AND named its own mirrors. Declaring a
# canonical source is not enough; nothing checked. check_registries() above was the right
# mechanism aimed at exactly one mirror, so the other seven rotted unwatched.
#
# This reads docs/harness/rule-owners.json (data, not code) and enforces the three legal shapes a
# second copy of a rule may take. Adding a rule = adding a row there, not editing this file.
# Registry schema + the reasoning: see that file's _readme / _the_three_legal_shapes.
# ─────────────────────────────────────────────────────────────────────────────

RULE_OWNERS = REPO / "docs" / "harness" / "rule-owners.json"


# A string SHAPED like an open-model id, whether or not it is one we currently use. Two forms:
#   (1) a hyphen/slash token carrying a parameter-size marker — `gpt-oss-120b`, `qwen3.5-35b-a3b`
#   (2) a `vendor/model` slug whose model half contains a digit — `zai-org/glm-4.7-flash`
#       (file paths are excluded by the extension look-behinds, or `docs/decisions/0005-*.md` would hit)
#
# WHY SHAPE AND NOT A LIST OF OUR IDS: the first version of this check forbade only the ids
# currently in model-roles.json — and a negative test proved it would have MISSED the very bug
# that prompted the audit. The seven stale mirrors named `gpt-oss-120b`, an id that had already
# been retired and so was absent from the canonical map. A stale id is by definition one the
# canonical file no longer knows about, so matching against the canonical set can never catch it.
MODEL_ID_SHAPE = re.compile(
    r"(?:(?<![\w./-])(?=[\w./-]*\d+(?:\.\d+)?b(?![\w]))[A-Za-z][\w.]*(?:[-/][\w.]+)+)"
    r"|(?:(?<![\w./-])[a-z][a-z0-9-]*/[a-z0-9][\w.-]*\d[\w.-]*"
    r"(?<!\.md)(?<!\.py)(?<!\.json)(?<!\.toml)(?<!\.sh)(?<!\.mjs))")


def _norm(s: str) -> str:
    """Collapse whitespace so a phrase check survives reflowing/rewrapping — we are proving the
    RULE still matches, not the line breaks."""
    return re.sub(r"\s+", " ", s).strip()


def check_rule_owners() -> list[str]:
    """Verify every rule in the registry: canonical exists, mirrors exist and hold their declared
    shape (pointer / verbatim / abridged / values), declared counts still match, and no doc has
    re-acquired a hardcoded model id. Missing registry is NOT an error — a project that hasn't
    adopted the pattern is skipped, not failed (same posture as the learning/knowledge checks)."""
    if not RULE_OWNERS.is_file():
        return []
    try:
        rules = json.loads(RULE_OWNERS.read_text(encoding="utf-8"))["rules"]
    except Exception as e:
        return [f"rule-owners: could not read {RULE_OWNERS.relative_to(REPO)}: {e}"]

    problems: list[str] = []


    def read(rel: str) -> str | None:
        p = REPO / rel
        return p.read_text(encoding="utf-8", errors="replace") if p.is_file() else None

    for rule in rules:
        rid = rule.get("id", "<unnamed>")

        # the harness-ownership design note — who may CHANGE this rule. `harness` propagates and overrides; `project` is a
        # local value a sync must never overwrite. Unowned is an ERROR, not a default: a rule whose
        # ownership was never decided is exactly the ambiguity that let every project drift.
        owner = rule.get("owner")
        if owner not in ("harness", "project"):
            problems.append(
                f"rule-owners [{rid}]: owner must be \"harness\" (mechanism — propagates and "
                f"overrides) or \"project\" (a local value a sync must not overwrite); got "
                f"{owner!r}. See the harness-ownership design note")

        canon_rel = rule.get("canonical", "")
        canon = read(canon_rel)
        if canon is None:
            problems.append(f"rule-owners [{rid}]: canonical file missing — {canon_rel}")
            continue

        # The canonical file still actually STATES the rule. Regex, not a literal phrase, because
        # a canonical source is often a different medium from its mirrors — ROLE_MAX_TOKENS is a
        # Python dict; the docs that mirror it are prose. Requiring identical text would force the
        # rule to live in the weaker of the two forms.
        for anchor in rule.get("canonical_anchors", []):
            if not re.search(anchor, canon):
                problems.append(
                    f"rule-owners [{rid}]: {canon_rel} is declared canonical but no longer matches "
                    f"/{anchor}/ — either the rule moved (update the registry) or the source was "
                    f"edited away while its copies live on")

        # The canonical file still holds the number of items the mirrors advertise.
        cc = rule.get("canonical_count")
        if cc:
            actual = len(re.findall(cc["pattern"], canon))
            if actual != cc["expected"]:
                problems.append(
                    f"rule-owners [{rid}]: {canon_rel} now has {actual} items but the registry "
                    f"(and every abridged mirror) declares {cc['expected']} — update both, or the "
                    f"summaries are lying about what they omit")

        # Files that merely POINT must still name the canonical — a pointer to nowhere is drift.
        for rel in rule.get("pointers", []):
            t = read(rel)
            if t is None:
                problems.append(f"rule-owners [{rid}]: pointer file missing — {rel}")
            elif Path(canon_rel).name not in t:
                problems.append(f"rule-owners [{rid}]: {rel} no longer points at {canon_rel}")

        for m in rule.get("mirrors", []):
            rel, kind = m.get("file", ""), m.get("kind")
            text = read(rel)
            if text is None:
                problems.append(f"rule-owners [{rid}]: mirror file missing — {rel}")
                continue

            if kind == "pointer":
                need = m.get("must_mention", Path(canon_rel).name)
                if need not in text:
                    problems.append(f"rule-owners [{rid}]: {rel} is declared pointer-only but "
                                    f"never mentions '{need}'")

            elif kind == "verbatim":
                for phrase in m.get("phrases", []):
                    if _norm(phrase) not in _norm(text):
                        problems.append(f"rule-owners [{rid}]: {rel} lost the verbatim phrase "
                                        f"\"{_norm(phrase)[:60]}…\" — it must match {canon_rel}")

            elif kind == "abridged":
                marker = m.get("marker", "")
                if marker and marker not in text:
                    problems.append(f"rule-owners [{rid}]: {rel} carries a partial copy but no "
                                    f"longer declares it — the marker '{marker}' is gone. An "
                                    f"undeclared partial copy is exactly what this check exists to stop")
                if Path(canon_rel).name not in text:
                    problems.append(f"rule-owners [{rid}]: abridged {rel} does not name its "
                                    f"canonical source {canon_rel}")

            elif kind == "values":
                pass  # handled by its dedicated checker (see `checker` field), e.g. check_registries()

            else:
                problems.append(f"rule-owners [{rid}]: {rel} has unknown mirror kind '{kind}' "
                                f"(legal: pointer / verbatim / abridged / values)")

        # No doc may carry a hardcoded model id — current OR retired. This is the check that would
        # have caught all seven stale mirrors on the day the models changed.
        for pattern in rule.get("forbid_model_ids_in", []):
            for p in sorted(REPO.glob(pattern)):
                if not p.is_file():
                    continue
                for i, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                    if "model-id-ok" in line:
                        continue  # deliberate opt-out (historical record, e.g. an audit report)
                    m = MODEL_ID_SHAPE.search(line)
                    if m:
                        problems.append(
                            f"rule-owners [{rid}]: {p.relative_to(REPO)}:{i} hardcodes the model id "
                            f"'{m.group(0)}' — name the ROLE/SLOT instead and let {canon_rel} "
                            f"resolve it (ids go stale, roles do not)")
                        break  # one report per file is enough to send someone to fix it
    return problems


#: Files allowed to name a concrete model id — the canonical registries and their tests.
#: Everything else names the ROLE and resolves through model-roles.json.
MODEL_ID_ALLOWED = {
    "model-roles.json",            # canonical role -> model map
    "local-models.toml",           # IDE-side copy, kept in sync by check_registries()
    "scripts/local-llm/role_model.py",       # the resolver itself
    "scripts/local-llm/fallback_test.py",    # fixtures assert against real ids
    "scripts/local-llm/memory_guard_test.py",
    "scripts/check-harness.py",    # this file (the allow-list and the message text)
    "docs/harness/rule-owners.json",
    "scripts/harness-gates/rule_owners_test.py",  # mutation fixtures need literal ids
}

#: Directories scanned for scattered model ids. Code and config only — prose mirrors are
#: already covered by check_rule_owners()'s per-rule model-id guard.
MODEL_ID_SCAN_DIRS = ("scripts", "tools", "bus", "evals", "pipeline", "learning-system")

#: Inline escape for a genuine, reviewed exception.
MODEL_ID_ESCAPE = "model-id-ok"

#: Stricter than MODEL_ID_SHAPE, which is tuned for PROSE and over-matches in code — it read
#: "secrets/ms365.env" and "hex/base64-ish" as model ids. Every real local model id carries a
#: parameter-size token (30b, 120b, 2b, a3b), so requiring one removes the false positives
#: without losing a single true one. Verified against every id in model-roles.json.
#: A separator before the size token is required — without it the pattern also matched bare
#: test-case labels like "d3b" and "F1b". Every real id is vendor/family SEPARATED from size
#: (qwen3-coder-30b, gpt-oss-120b, openai/gpt-oss-20b, qwen3.5-2b).
MODEL_ID_CODE_SHAPE = re.compile(
    r"(?<![\w./-])[A-Za-z][\w.]*[-/][\w./-]*?\d+(?:\.\d+)?b(?![\w])")


def check_model_id_scatter() -> list[str]:
    """No source or config file may hardcode a concrete model id — name the ROLE instead.

    WHY (the maintainer, 2026-07-25): models change every few weeks. An id written into N files across
    M projects is N x M edits every time one is swapped, and in practice those edits are
    missed — which is not merely untidy. On 2026-07-25 nine files across four tools named a
    model id that `model-roles.json` had never heard of; every call asked the local runtime
    for a model that was not loaded, so LM Studio JIT-loaded it (multi-GB, never unloaded)
    and the machine's memory filled. A stale id does not just fail, it ALLOCATES.

    The role is the stable address: `model-roles.json` is the single file that resolves it,
    so a model swap is one edit and every caller follows automatically.

    This check exists because the 2026-07-25 rule-integrity audit fixed the DOC mirrors and
    left the CODE — declaring a canonical source is not enough; only a check that fires
    prevents drift. Add `# model-id-ok` on the line for a reviewed exception.

    No model-roles.json = local models not adopted (e.g. only model-roles.example.json ships)
    → skipped, not failed — same posture as check_registries.
    """
    if not (REPO / "model-roles.json").is_file():
        return []
    try:
        declared = {m.get("id") for m in json.loads(
            (REPO / "model-roles.json").read_text(encoding="utf-8")
        )["local"]["models"].values() if m.get("id")}
    except Exception as e:
        return [f"model-id scatter: could not read model-roles.json: {e}"]

    problems: list[str] = []
    exts = {".py", ".json", ".toml", ".sh", ".mjs", ".ts", ".js", ".rs"}
    for d in MODEL_ID_SCAN_DIRS:
        root = REPO / d
        if not root.is_dir():
            continue
        for p in sorted(root.rglob("*")):
            if p.suffix not in exts or not p.is_file():
                continue
            rel = p.relative_to(REPO).as_posix()
            # scripts/*/state/ is generated run-state: a RECORD of which model ran, not a
            # configured choice. Rewriting history there would be a lie, not a fix.
            if (rel in MODEL_ID_ALLOWED or "__pycache__" in rel
                    or "/node_modules/" in rel or "/state/" in rel):
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            for i, line in enumerate(text.splitlines(), 1):
                if MODEL_ID_ESCAPE in line:
                    continue
                m = MODEL_ID_CODE_SHAPE.search(line)
                if not m:
                    continue
                hit = m.group(0)
                # Both are failures, but they fail differently and deserve different advice:
                # an UNDECLARED id can never be loaded, so it cold-loads on every single call.
                where = "declared in" if hit in declared else "NOT EVEN IN"
                problems.append(
                    f"model-id scatter: {rel}:{i} hardcodes model id '{hit}' "
                    f"({where} model-roles.json) — name the ROLE and resolve via "
                    f"scripts/local-llm/role_model.py, or mark the line '# {MODEL_ID_ESCAPE}'")
                break  # one report per file is enough to send someone to fix it
    return problems


def check_knowledge_freshness() -> list[str]:
    """Knowledge-freshness guard (AGENTS.md operating discipline #3, the D100-class rule): every
    LLM's inference is frozen at its training cutoff, so the harness — not any model's memory —
    enforces that platform research stays current. Every file in your dated platform-capability notes
    must carry 'Last verified: YYYY-MM-DD'; each may declare 'Freshness-window: N days' (default 45;
    tiers: AI market 30 · toolchain 45 · platform services 60 · OS 90). Stale/undated → FAIL, which
    nags whichever model holds the seat — model-agnostic by construction. A missing directory is NOT
    an error (a fresh project hasn't started its audits yet — harness adoption seeds the README)."""
    import datetime
    DEFAULT_WINDOW_DAYS = 45
    problems: list[str] = []
    cap_dir = REPO / "docs" / "research" / "platform-capabilities"
    if not cap_dir.is_dir():
        return []
    today = datetime.date.today()
    for f in sorted(cap_dir.glob("*.md")):
        if f.name == "README.md":
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        # NOTE: tolerate markdown emphasis around the label — capability files are written for
        # humans and commonly use '**Last verified:** 2026-07-19'. Matching only the bare
        # label silently passed every bolded file through as undated (bug found 2026-07-19
        # in a sibling project: all four capability files were failing this check unnoticed).
        m = re.search(r"Last verified:\**\s*(\d{4}-\d{2}-\d{2})", text)
        rel = f.relative_to(REPO)
        if not m:
            problems.append(f"knowledge: {rel} has no 'Last verified: YYYY-MM-DD' line")
            continue
        try:
            verified = datetime.date.fromisoformat(m.group(1))
        except ValueError:
            problems.append(f"knowledge: {rel} has an unparseable Last-verified date '{m.group(1)}'")
            continue
        wm = re.search(r"Freshness-window:\**\s*(\d{1,3})\s*days", text)
        window = int(wm.group(1)) if wm else DEFAULT_WINDOW_DAYS
        age = (today - verified).days
        if age > window:
            problems.append(
                f"knowledge: {rel} is {age} days stale (window {window}) — run /update-research or the /provider-watch platform sweep")
    return problems


def _read_settings_env() -> list[tuple[str, dict]]:
    """Load the env block from .claude/settings.json (+ settings.local.json). Returns
    [(relpath, env_dict), ...]. check-harness otherwise never opens settings.json — which is
    exactly why a runtime-breaking placeholder like [LOCAL_ENDPOINT] hid there (audit 2026-07-21)."""
    out: list[tuple[str, dict]] = []
    for name in (".claude/settings.json", ".claude/settings.local.json"):
        p = REPO / name
        if not p.is_file():
            continue
        try:
            env = json.loads(p.read_text()).get("env", {})
        except Exception:
            continue
        if isinstance(env, dict):
            out.append((name, env))
    return out


def check_settings_placeholders() -> list[str]:
    """Flag unfilled [TOKEN] placeholders in settings.json env VALUES — the runtime config
    block find_placeholders() does NOT scan. Skips '//'-prefixed comment keys (a documented
    convention that legitimately names example tokens). Closes the blind spot that let
    [LOCAL_ENDPOINT] break rag.py unnoticed."""
    problems: list[str] = []
    for name, env in _read_settings_env():
        for key, val in env.items():
            if key.startswith("//") or not isinstance(val, str):
                continue
            for m in TOKEN_RE.finditer(val):
                tok = m.group(1)
                if tok.startswith("REDACTED") or tok in IGNORE_TOKENS:
                    continue
                problems.append(f"settings: {name} env '{key}' still holds placeholder [{tok}]")
    return problems


def check_learning_health() -> list[str]:
    """Surface a broken/empty learning DB at the harness gate — the class of bug the
    2026-07-21 silent-capture incident was (a source that captured nothing while reporting
    success). Only runs when the project has wired LEARNING_DATA_DIR to a real path; a fresh
    project that hasn't opted in is skipped, not failed."""
    problems: list[str] = []
    data_dir = None
    for _, env in _read_settings_env():
        v = env.get("LEARNING_DATA_DIR")
        if isinstance(v, str) and v and not v.startswith("["):
            data_dir = Path(v)
            break
    if data_dir is None:
        return []  # learning not wired for this project — nothing to assert
    if not data_dir.is_dir():
        return [f"learning: LEARNING_DATA_DIR is set but the vault dir does not exist: {data_dir}"]
    if not (data_dir / "RAG-Index" / "index.json").is_file():
        problems.append(f"learning: vault has no RAG index yet ({data_dir}/RAG-Index/index.json) "
                        f"— run learning-system/rag.py index")
    return problems


# ─────────────────────────────────────────────────────────────────────────────
# Verdict-vocabulary drift — a value-level twin of check_rule_owners() above.
#
# WHY (adopted from the orchestration project, 2026-07-27): the gate log's verdict column
# (docs/status/verification-gate.log, tab-separated, column 2) is written by TWO producers
# — verification_gate.py (the V_* constants, plus its own literal `_log()` calls using the same
# values) and commit_gate.py / push_gate.py (both import the V_* constants) — and COUNTED by
# exactly ONE consumer, _gate_health() in session_gate.py. On 2026-07-26 the two sides had
# drifted ("block" vs "BLOCKED") and every real block the live gate issued was invisible while the
# SessionStart banner still reported "alive — 0 blocked". The V_* constants + the keep-in-sync
# comments on both sides (see verification_gate.py's V_* block and the comment above
# _gate_health()) fixed THAT drift, but nothing mechanically stops the next one: a new alarm
# verdict can still be added to a producer without anyone teaching the watchdog to count it.
# Declaring a canonical vocabulary is not enough — only a check that fires prevents drift (the
# 2026-07-25 rule-integrity lesson, applied to a VALUE this time instead of a RULE).
#
# This does not restate the keep-in-sync notes already living at both ends — it enforces them.
# Mutation-tested by scripts/harness-gates/verdict_vocab_test.py (run it after changing this check).
# ─────────────────────────────────────────────────────────────────────────────

#: pass is the baseline "examined, nothing to answer for" verdict. _gate_health() deliberately
#: gives it no dedicated counter — the log's total line count already reflects it — so it is
#: exempt from the "every verdict must be counted" rule below. Every OTHER V_* constant is an
#: alarm (something a human should be able to see from the banner) and must be counted.
_BASELINE_VERDICT_CONST = "V_PASS"

#: The pre-2026-07-26 spelling commit_gate.py used to write for a block. No producer writes it any
#: more, but real log HISTORY still contains it (see the comment above _gate_health() in
#: session_gate.py), so the watchdog must keep matching it even though no current producer scan
#: will ever surface it.
_LEGACY_HISTORICAL_VERDICTS = {"block"}

#: `V_NAME = "value"` — the vocabulary, defined in exactly one place (verification_gate.py).
_V_CONST_RE = re.compile(r'^(V_[A-Z_]+)\s*=\s*"([^"]+)"', re.MULTILINE)
#: A bare string literal handed to `_log(root, "...", ...)` — the shape a producer takes when it
#: bypasses the V_* constants (by design in verification_gate.py's own calls; a BYPASS everywhere
#: else, see the second failure mode below).
_LOG_LITERAL_RE = re.compile(r'_log\(\s*root\s*,\s*"([^"]*)"')
#: One of _gate_health()'s `"\t<verdict>\t" in ln` membership tests.
_WATCHDOG_MEMBERSHIP_RE = re.compile(r'"\\t([^"\\]+)\\t"\s+in\s+ln')


def check_verdict_vocab(root: Path = REPO) -> list[str]:
    """Verify every verdict a gate producer can write is COUNTED by the SessionStart watchdog.

    Two independent failure modes, because they are two different ways the vocabulary rots:
      1. VOCAB DRIFT — a verdict verification_gate.py can write (a V_* constant, or one of its own
         literal `_log()` calls using the same value) is not matched by any of _gate_health()'s
         `"\\t...\\t" in ln` membership tests. V_PASS is exempt (see _BASELINE_VERDICT_CONST); the
         legacy "block" spelling must stay counted even with no live producer (see
         _LEGACY_HISTORICAL_VERDICTS) — it is in log history.
      2. CONSTANT BYPASS — any *.py under scripts/harness-gates/ calls `_log(root, "<literal>", ...)`
         with a bare string outside the accepted spellings above: a future producer writing its
         own ad-hoc verdict instead of importing V_* is exactly how the vocabulary forked before.

    Missing verification_gate.py or session_gate.py => project hasn't adopted the gate pattern =>
    skipped, not failed (same posture as check_rule_owners / check_away_queue).

    `root` defaults to the real repo but is a parameter so scripts/harness-gates/verdict_vocab_test.py
    can point it at a temp-dir COPY of scripts/harness-gates/ to prove a mutation is actually caught,
    without ever touching the real gate scripts (they are hot-path enforcement, not a test fixture).
    """
    hg_dir = root / "scripts" / "harness-gates"
    vg_path = hg_dir / "verification_gate.py"
    sg_path = hg_dir / "session_gate.py"
    if not vg_path.is_file() or not sg_path.is_file():
        return []

    vg_text = vg_path.read_text(encoding="utf-8", errors="replace")
    sg_text = sg_path.read_text(encoding="utf-8", errors="replace")

    const_map = dict(_V_CONST_RE.findall(vg_text))  # {"V_PASS": "pass", "V_BLOCKED": "BLOCKED", ...}
    if not const_map:
        return [f"verdict-vocab: no V_* constants found in {vg_path.relative_to(root)} — "
                f"has the vocabulary moved? update check_verdict_vocab() to follow it"]

    # Everything a current producer can actually write: the V_* constants ARE the vocabulary, and
    # verification_gate.py's own direct literals (kept there for its module's own readability) must
    # be a SUBSET of the same values — union rather than replace, so a stray typo among them still
    # shows up as "written but not counted" instead of silently forming a second vocabulary.
    producer_verdicts = set(const_map.values()) | set(_LOG_LITERAL_RE.findall(vg_text))
    baseline = const_map.get(_BASELINE_VERDICT_CONST, "pass")
    alarm_verdicts = producer_verdicts - {baseline}

    watchdog_verdicts = set(_WATCHDOG_MEMBERSHIP_RE.findall(sg_text))

    problems: list[str] = []

    uncounted = sorted(alarm_verdicts - watchdog_verdicts)
    if uncounted:
        problems.append(
            f"verdict-vocab: producer verdict(s) {uncounted} are written by "
            f"{vg_path.relative_to(root)} but no \"\\t<verdict>\\t\" membership test in "
            f"{sg_path.relative_to(root)}'s _gate_health() counts them — a block/override/error/"
            f"fail-open under this spelling would be invisible in the SessionStart banner (the "
            f"2026-07-26 'block' vs 'BLOCKED' seam, repeating).")

    missing_legacy = sorted(_LEGACY_HISTORICAL_VERDICTS - watchdog_verdicts)
    if missing_legacy:
        problems.append(
            f"verdict-vocab: legacy spelling(s) {missing_legacy} are no longer counted by "
            f"{sg_path.relative_to(root)}'s _gate_health() — real log HISTORY still uses them "
            f"(pre-2026-07-26 commits), so removing the match silently zeroes out old blocks.")

    # Failure mode 2: a future producer bypassing the V_* constants with a bare literal verdict.
    # `*_test.py` is excluded — a mutation test legitimately writes an off-vocabulary literal
    # STRING (as a fixture, not a real _log() call) to prove this very check fires on it; scanning
    # test files would make this check fail on its own test suite (same posture as
    # MODEL_ID_ALLOWED exempting mutation-fixture files above).
    accepted = producer_verdicts | _LEGACY_HISTORICAL_VERDICTS
    for p in sorted(hg_dir.glob("*.py")):
        if p.name.endswith("_test.py"):
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        for i, line in enumerate(text.splitlines(), 1):
            m = re.search(r'_log\(\s*root\s*,\s*"([^"]*)"', line)
            if m and m.group(1) not in accepted:
                problems.append(
                    f"verdict-vocab: {p.relative_to(root)}:{i} logs a bare verdict literal "
                    f"'{m.group(1)}' that bypasses the V_* constants in "
                    f"{vg_path.relative_to(root)} — name a V_* constant (add one there if this is "
                    f"genuinely new) so the producers' vocabulary and the watchdog's cannot fork.")
    return problems


#: The machine-drainable execution queue. A project adopts it by creating this file; the shipped
#: away-queue.example.json shows the schema and doubles as the validator's test corpus on a tree
#: that has not adopted the pattern yet.
AWAY_QUEUE = REPO / "docs" / "status" / "away-queue.json"


def check_away_queue() -> list[str]:
    """Validate the away-queue's MACHINE-READABLE contract (the loop layer's input).

    The queue is the loop layer's INPUT: a drain run takes items top-down and must be able to
    PROVE it may act — from fields, not from prose it might misread. So every item must carry:
      actionable (bool)          — may an autonomous run take this item at all?
      blocked_on (str)           — REQUIRED non-empty when actionable is false: the machine-readable
                                   form of "DO NOT ACT" / "needs the owner" / "other repo". An
                                   unactionable item with no stated blocker is a silent trap.
      acceptance (str)           — REQUIRED non-empty when actionable is true: how a drain run
                                   knows the item is DONE (feeds scripts/qas/verify.py).
      gate (str|null)            — which gate applies before "done", if any.
      rank (unique), item, why   — the original human contract, still binding.
    Missing file = project hasn't adopted the pattern → skipped, not failed (house posture).
    Mutation-tested by scripts/harness-gates/away_queue_test.py — every rule proven able to fire."""
    if not AWAY_QUEUE.is_file():
        return []
    try:
        data = json.loads(AWAY_QUEUE.read_text(encoding="utf-8"))
    except Exception as e:
        return [f"away-queue: unreadable JSON ({e}) — a drain run would silently do nothing"]
    problems: list[str] = []
    ranks: list = []
    for i, it in enumerate(data.get("queue", [])):
        tag = f"away-queue item #{i} (rank {it.get('rank', '?')})"
        for field in ("rank", "item", "why"):
            if field not in it:
                problems.append(f"{tag}: missing '{field}'")
        ranks.append(it.get("rank"))
        if not isinstance(it.get("actionable"), bool):
            problems.append(f"{tag}: 'actionable' must be true/false — a drain run may not guess")
        elif it["actionable"]:
            if not (isinstance(it.get("acceptance"), str) and it["acceptance"].strip()):
                problems.append(f"{tag}: actionable but no 'acceptance' — a loop cannot know done")
        else:
            if not (isinstance(it.get("blocked_on"), str) and it["blocked_on"].strip()):
                problems.append(f"{tag}: not actionable but no 'blocked_on' — the protection "
                                f"exists only in prose, which is what the schema retires")
    dupes = sorted({r for r in ranks if ranks.count(r) > 1})
    if dupes:
        problems.append(f"away-queue: duplicate rank(s) {dupes} — drain order is ambiguous")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser(description="Harness consistency check (placeholders + registries).")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--registries-only", action="store_true",
                    help="check only registry agreement, ignore unfilled placeholders "
                         "(for the UNFILLED template's own CI; filled projects run the full check)")
    args = ap.parse_args()

    placeholders = [] if args.registries_only else find_placeholders()
    settings_ph = [] if args.registries_only else check_settings_placeholders()
    registry = check_registries()
    rule_owners = check_rule_owners()
    verdict_vocab = check_verdict_vocab()
    model_ids = check_model_id_scatter()
    knowledge = check_knowledge_freshness()
    learning = check_learning_health()
    away_queue = check_away_queue()
    ok = (not placeholders and not settings_ph and not registry
          and not rule_owners and not verdict_vocab and not model_ids and not knowledge
          and not learning and not away_queue)

    if args.json:
        print(json.dumps({
            "ok": ok,
            "unfilled_placeholders": [{"file": f, "line": n, "token": t} for f, n, t in placeholders],
            "settings_placeholders": settings_ph,
            "registry_problems": registry,
            "rule_owner_problems": rule_owners,
            "verdict_vocab_problems": verdict_vocab,
            "model_id_problems": model_ids,
            "knowledge_problems": knowledge,
            "learning_problems": learning,
            "away_queue_problems": away_queue,
        }, indent=2))
        return 0 if ok else 1

    if placeholders:
        tokens = sorted({t for _, _, t in placeholders})
        print(f"✗ {len(placeholders)} unfilled placeholder(s) across {len({f for f,_,_ in placeholders})} "
              f"file(s) — tokens: {', '.join('['+t+']' for t in tokens)}")
        for f, n, t in placeholders[:40]:
            print(f"    {f}:{n}  [{t}]")
        if len(placeholders) > 40:
            print(f"    … and {len(placeholders) - 40} more")
        print("  (If this IS the unfilled template, that's expected — run harness adoption first.)")
    elif args.registries_only:
        print("• placeholder check SKIPPED (--registries-only)")
    else:
        print("✓ no unfilled placeholders in harness files")

    if settings_ph:
        print("✗ runtime placeholders in .claude/settings.json env (breaks at runtime, not caught above):")
        for m in settings_ph:
            print(f"    {m}")
    else:
        print("✓ no unfilled placeholders in settings.json env values")

    if registry:
        print("✗ model registry problems:")
        for m in registry:
            print(f"    {m}")
    else:
        print("✓ model-roles.json and local-models.toml agree")

    if rule_owners:
        print("✗ rule-owner integrity problems (a rule drifted from its canonical source):")
        for m in rule_owners:
            print(f"    {m}")
    else:
        n = 0
        if RULE_OWNERS.is_file():
            try:
                n = len(json.loads(RULE_OWNERS.read_text())["rules"])
            except Exception:
                n = 0
        print(f"✓ rule-owner integrity: {n} rule(s) match their canonical source"
              if n else "✓ rule-owner integrity (registry not adopted — skipped)")

    if verdict_vocab:
        print("✗ verdict-vocabulary drift (a gate verdict the watchdog cannot count):")
        for m in verdict_vocab:
            print(f"    {m}")
    else:
        print("✓ every gate verdict is counted by the session watchdog (or gates not adopted)")

    if model_ids:
        print("✗ hardcoded model ids (name the ROLE — ids go stale, roles do not):")
        for m in model_ids:
            print(f"    {m}")
    else:
        print("✓ no hardcoded model ids outside the canonical registries")

    if knowledge:
        print("✗ knowledge-freshness problems (discipline #3 — work from LIVE knowledge):")
        for m in knowledge:
            print(f"    {m}")
    else:
        print("✓ platform-capability research is fresh (or not yet started)")

    if learning:
        print("✗ learning-DB health (a corpus that silently stops growing is a failure):")
        for m in learning:
            print(f"    {m}")
    else:
        print("✓ learning DB healthy (or not wired for this project)")

    if away_queue:
        print("✗ away-queue schema problems (a drain run could not trust this queue):")
        for m in away_queue:
            print(f"    {m}")
    else:
        print("✓ away-queue is machine-drainable (or not adopted — skipped)")

    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
