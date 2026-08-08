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
import os
import re
import subprocess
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
    ".claude/*.md",  # top-level .claude docs (scan blind spot found 2026-08-07, AOL rank-9 self-sweep)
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


def _repo_file_set() -> set[Path] | None:
    """Absolute paths of every file git considers part of the repo — tracked OR untracked-but-not-
    ignored — or None if git cannot answer.

    ⚠️ THE SET IS "NOT GITIGNORED", NOT "TRACKED", AND THE DIFFERENCE IS THE WHOLE POINT. The first
    version of this filter used `git ls-files` (tracked only), and the rule-owner MUTATION PROOF
    immediately went red: it plants violations in NEW files, which are untracked by definition, so
    three cases that MUST fail started passing. A brand-new uncommitted file is part of the shipping
    surface — it is one `git add` from being the thing that ships. Only an IGNORED file is genuinely
    outside the rule's subject matter. Carrying the wrong first fix in this docstring is deliberate:
    "restrict it to tracked files" is the obvious repair and it is wrong.

    None means "do not filter", on purpose: outside a git checkout (a tarball, a CI export) the
    honest fallback is to scan EVERYTHING rather than to silently check nothing. A gate that quietly
    narrows to an empty set is indistinguishable from a gate that passed —
    docs/design/why-tests-pass-but-tools-are-weak.md.

    Grafted from an audit (prove-then-generalize), 2026-08-02: its globs walked the
    filesystem and read a gitignored export of the owner's own private data, reporting a "hardcoded
    model id" that was in fact an item UUID. A gate that inspects what can never ship reports
    problems nobody can fix by editing the repo.
    """
    if _repo_file_set.cache is not _MISSING:
        return _repo_file_set.cache
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            cwd=REPO, capture_output=True, timeout=30)
        if out.returncode != 0:
            _repo_file_set.cache = None
        else:
            _repo_file_set.cache = {
                REPO / n for n in out.stdout.decode("utf-8", "replace").split("\0") if n
            }
    except Exception:
        _repo_file_set.cache = None
    return _repo_file_set.cache


_MISSING = object()
_repo_file_set.cache = _MISSING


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
        # SKIP GITIGNORED FILES. The globs walk the FILESYSTEM, so without this they also read
        # ignored working files — build output, local exports, scratch data — and flag "problems"
        # nobody can fix by editing the repo. Ignored files are SKIPPED, not exempted: they are
        # outside the rule's subject matter entirely, which is why this is not an
        # `exempt_from_model_id_ban` entry — those are deliberate carve-outs WITHIN the shipping
        # surface and must stay reviewable. See `_repo_file_set` for why the set is "not ignored"
        # and NOT "tracked" — that distinction broke the mutation proof once already.
        in_repo = _repo_file_set()
        for pattern in rule.get("forbid_model_ids_in", []):
            for p in sorted(REPO.glob(pattern)):
                if not p.is_file() or (in_repo is not None and p not in in_repo):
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
#:
#: AND A FAMILY NAME IS REQUIRED — the leading `(?=[\w.]*[A-Za-z]{3})` lookahead (away-queue rank
#: 44, 2026-08-05). Without it the pattern fired on any `X<digits><letter>/Y<digits>b`-shaped token,
#: which is the shape of an ordinary TEST-CASE LABEL in a comment: `C10a/C10b`, `T41a/T41b`,
#: `H1a/H1b`. It happened twice in one day, both times blocking a commit, and both times the
#: "fix" applied was to reword the English — which is the wrong repair and the reason this one is
#: worth making. A gate that fires on prose teaches people to edit prose, and this gate guards
#: model-id containment.
#:
#: The discriminator is structural, not a blocklist: every real model id carries a FAMILY of at
#: least three consecutive letters before its first separator (qwen3, gpt, openai, qwen3.5), while
#: a case label has one or two (C10a, T41a, H1a). `[\w.]*` cannot cross `-` or `/`, so the
#: lookahead is scoped to that first segment. VERIFIED against every id in the canonical
#: model-roles.json — qwen3-coder-30b-a3b-instruct-dwq-v2, qwen/qwen3.6-35b-a3b(:2),
#: openai/gpt-oss-20b — all still match, and all four known false positives stop matching.
#: Teeth: check_teeth_test group F, which asserts BOTH directions.
MODEL_ID_CODE_SHAPE = re.compile(
    r"(?<![\w./-])(?=[\w.]*[A-Za-z]{3})[A-Za-z][\w.]*[-/][\w./-]*?\d+(?:\.\d+)?b(?![\w])")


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


def check_learning_health(skip_placeholder_findings: bool = False) -> list[str]:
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
    # The endpoint finding is a PLACEHOLDER-family finding, so it honors --registries-only exactly
    # as find_placeholders/check_settings_placeholders do — the unfilled template legitimately
    # carries [LOCAL_ENDPOINT], and rule_owners_test's baseline runs in that mode. (Learned
    # 2026-07-29: adding it unconditionally broke that suite's baseline within the hour — the
    # replay argument of ADR 0014, demonstrated on the check that was being fixed.)
    # The embeddings endpoint is asserted BEFORE the vault, and independently of it. Without this,
    # an unset LEARNING_DATA_DIR returned [] and the report printed "✓ learning DB healthy" for a
    # subsystem that could not run at all — rag.py died on `[LOCAL_ENDPOINT]/embeddings`. That is
    # the exact failure this function's docstring says it exists to catch (a source reporting
    # success while producing nothing), reproduced inside the check itself: it could not tell
    # "not wired, fine" from "wired but broken". Found 2026-07-29 when a reindex crashed while
    # this check was green. (docs/strategies/no-unfalsifiable-confirmation.md)
    for _, env in _read_settings_env():
        if skip_placeholder_findings:
            break
        v = env.get("LOCAL_LLM_BASE_URL")
        if isinstance(v, str) and v.strip().startswith("["):
            problems.append(
                f"learning: LOCAL_LLM_BASE_URL is the unfilled placeholder {v!r}, so rag.py cannot "
                f"embed — index/query are unavailable until harness adoption fills it "
                f"(expected in the UNFILLED TEMPLATE; a real defect in a filled project)")
            break

    if data_dir is None:
        return problems  # learning not otherwise wired — nothing further to assert
    if not data_dir.is_dir():
        # APPEND, never `return [...]`. A bare return here discards the endpoint finding collected
        # above, so a project with BOTH an unfilled embeddings endpoint and a missing vault heard
        # about only one of them — one report, one fix, still broken. That is FC-001's own family
        # (a check reporting less than it found) reproduced inside the check that exists to catch
        # it. Fixed 2026-07-29 by owner ruling; teeth:
        # check_teeth_test:C4-MUTATION-endpoint-and-missing-vault-both-reported.
        problems.append(
            f"learning: LEARNING_DATA_DIR is set but the vault dir does not exist: {data_dir}")
        return problems  # vault absent — the index assertion below cannot mean anything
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

#: The ONE canonical verdict table (ADR 0013 kernel §1 — the reconciliation the withdrawn ADR
#: tripped over). Declares every producer of verdict-shaped strings, each producer's vocabulary
#: AS EMITTED (frozen — see the file's freeze rule), and the explicit gate-log <-> qas mapping.
#: A producer file NOT listed there is a producer nobody scans — FC-003's class, which is how
#: verify.py's vocabulary sat outside this check's scan surface until 2026-07-29.
VERDICT_TABLE_REL = "docs/harness/verdict-vocabulary.md"

#: The two producers the table may never silently drop: the defining file of each vocabulary.
#: Removing a row from the producers block would otherwise shrink the scan surface invisibly —
#: the same move as deleting a rule from the rule-owner registry.
_REQUIRED_VERDICT_PRODUCERS = {
    "scripts/harness-gates/verification_gate.py",
    "scripts/qas/verify.py",
}

#: verify.py's vocabulary is defined in ONE tuple assignment
#: (`PASS, FAIL, NEEDS_OWNER, SKIP = "PASS", ...`). This matches that shape generically —
#: several ALL-CAPS names assigned several string literals on one line — so the extraction
#: follows the definition if it is ever reformatted, and drift in any VALUE is caught.
_QAS_VERDICT_ASSIGN_RE = re.compile(
    r'^[A-Z_]+(?:\s*,\s*[A-Z_]+)+\s*=\s*("[^"]+"(?:\s*,\s*"[^"]+")+)\s*$', re.MULTILINE)


def _parse_verdict_table(text: str) -> tuple[dict[str, str], dict[str, set[str]],
                                             list[tuple[str, str]], list[str]]:
    """Parse the canonical table's three machine blocks.

    Returns (producers {path: vocab-key}, vocabularies {key: {verdicts}},
    mapping [(gate, qas), ...] with "(none)" preserved, problems). Format is fixed by
    docs/harness/verdict-vocabulary.md §"Adding to this table" — keep the two in sync.
    """
    problems: list[str] = []

    def _block(tag: str) -> str | None:
        m = re.search(rf"```{tag}\n(.*?)```", text, re.DOTALL)
        return m.group(1) if m else None

    producers: dict[str, str] = {}
    vocabs: dict[str, set[str]] = {}
    mapping: list[tuple[str, str]] = []

    blk = _block("verdict-producers")
    if blk is None:
        problems.append("verdict-vocab: canonical table has no ```verdict-producers``` block")
    else:
        for ln in blk.splitlines():
            if not ln.strip():
                continue
            m = re.fullmatch(r"(\S+)\s*::\s*(\S+)", ln.strip())
            if m:
                producers[m.group(1)] = m.group(2)
            else:
                problems.append(f"verdict-vocab: unparseable producers line: {ln.strip()!r}")

    blk = _block("verdict-vocabulary")
    if blk is None:
        problems.append("verdict-vocab: canonical table has no ```verdict-vocabulary``` block")
    else:
        for ln in blk.splitlines():
            if not ln.strip():
                continue
            m = re.fullmatch(r"(\S+)\s*::\s*(.+)", ln.strip())
            if m:
                vocabs[m.group(1)] = {v.strip() for v in m.group(2).split("|") if v.strip()}
            else:
                problems.append(f"verdict-vocab: unparseable vocabulary line: {ln.strip()!r}")

    blk = _block("verdict-mapping")
    if blk is None:
        problems.append("verdict-vocab: canonical table has no ```verdict-mapping``` block")
    else:
        for ln in blk.splitlines():
            if not ln.strip():
                continue
            m = re.fullmatch(r"(\S+)\s*<->\s*(\S+)", ln.strip())
            if m:
                mapping.append((m.group(1), m.group(2)))
            else:
                problems.append(f"verdict-vocab: unparseable mapping line: {ln.strip()!r}")

    return producers, vocabs, mapping, problems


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
      3. TABLE DRIFT (widened 2026-07-29, ADR 0013 kernel §1 — away-queue rank 4). The harness has
         TWO verdict vocabularies (gate-log AND scripts/qas/verify.py's PASS/FAIL/NEEDS-OWNER/SKIP);
         modes 1-2 scanned only the first, so verify.py sat entirely outside the scan surface —
         FC-003's class still open across two files, and the seam the withdrawn ADR 0013 fell into
         (its draft enum matched NEITHER vocabulary). Now docs/harness/verdict-vocabulary.md is the
         one canonical table and this check verifies, per producer listed there:
           a. the two defining producers are listed and their files exist;
           b. every listed producer's vocabulary key has a row (a producer added to the list
              without a declared vocabulary is the invisible-fork move);
           c. the gate-log row equals the V_* constants, the gate-log-legacy row equals
              _LEGACY_HISTORICAL_VERDICTS, and the qas row equals verify.py's actual tuple
              assignment — exact set equality, so drift in EITHER direction fires;
           d. any OTHER (future) producer's declared verdicts at least appear as quoted literals
              in its file — a floor until it gets an exact extractor here;
           e. the mapping block covers every live verdict of both vocabularies exactly once —
              a new verdict cannot land without an explicit counterpart-or-(none) decision.
         Table absent => project hasn't adopted it => modes 1-2 still run, mode 3 is skipped
         (house posture; in THIS repo deleting the table also fails check_rule_owners, which
         registers it as canonical).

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

    # Failure mode 3: drift against the ONE canonical table (see the docstring). Every finding
    # below is FC-003's class — a verdict value forking between where it is written and where it
    # is declared/counted — now enforced across BOTH vocabularies instead of one.
    table_path = root / VERDICT_TABLE_REL
    if not table_path.is_file():
        return problems  # table not adopted — modes 1-2 above still hold
    producers, vocabs, mapping, table_problems = _parse_verdict_table(
        table_path.read_text(encoding="utf-8", errors="replace"))
    problems.extend(table_problems)

    for req in sorted(_REQUIRED_VERDICT_PRODUCERS - set(producers)):
        problems.append(
            f"verdict-vocab: {req} defines a verdict vocabulary but is missing from "
            f"{VERDICT_TABLE_REL}'s producers block — the scan surface may not silently shrink "
            f"(FC-003: an unlisted producer is a producer nobody scans).")

    for prod_rel, key in sorted(producers.items()):
        if not (root / prod_rel).is_file():
            problems.append(
                f"verdict-vocab: {VERDICT_TABLE_REL} lists producer {prod_rel} but the file does "
                f"not exist — remove the row or fix the path.")
            continue
        if key not in vocabs:
            problems.append(
                f"verdict-vocab: producer {prod_rel} is listed with vocabulary key '{key}' but "
                f"{VERDICT_TABLE_REL} declares no such vocabulary row — a producer without a "
                f"declared vocabulary is exactly how the next fork happens invisibly (FC-003).")
            continue
        if key in ("gate-log", "qas"):
            continue  # exact-extraction producers, compared below
        # Future producer with a new vocabulary: a containment floor until it gets an exact
        # extractor above — every declared verdict must at least appear quoted in the file.
        prod_text = (root / prod_rel).read_text(encoding="utf-8", errors="replace")
        for v in sorted(vocabs[key]):
            if f'"{v}"' not in prod_text and f"'{v}'" not in prod_text:
                problems.append(
                    f"verdict-vocab: {VERDICT_TABLE_REL} declares '{v}' for producer {prod_rel} "
                    f"but the string never appears in that file — declaration and emission have "
                    f"already forked (FC-003). Add an exact extractor in check_verdict_vocab().")

    # gate-log: the table must equal the V_* constants (the emission site, frozen history).
    declared_gate = vocabs.get("gate-log")
    if declared_gate is not None and declared_gate != set(const_map.values()):
        problems.append(
            f"verdict-vocab: {VERDICT_TABLE_REL}'s gate-log row {sorted(declared_gate)} does not "
            f"equal the V_* constants in {vg_path.relative_to(root)} "
            f"{sorted(const_map.values())} — the canonical table and the emission site disagree "
            f"(FC-003). Emitted strings are frozen; fix the table (or, for a genuinely new "
            f"verdict, add it to BOTH plus the mapping and the watchdog).")
    declared_legacy = vocabs.get("gate-log-legacy")
    if declared_legacy is not None and declared_legacy != _LEGACY_HISTORICAL_VERDICTS:
        problems.append(
            f"verdict-vocab: {VERDICT_TABLE_REL}'s gate-log-legacy row {sorted(declared_legacy)} "
            f"does not equal the historical set {sorted(_LEGACY_HISTORICAL_VERDICTS)} — log "
            f"HISTORY does not change; fix the table.")

    # qas: the table must equal what scripts/qas/verify.py actually assigns — the half of
    # FC-003's class that was outside the scan surface entirely before this widening.
    qas_rel = "scripts/qas/verify.py"
    declared_qas = vocabs.get("qas")
    if declared_qas is not None and (root / qas_rel).is_file():
        m = _QAS_VERDICT_ASSIGN_RE.search(
            (root / qas_rel).read_text(encoding="utf-8", errors="replace"))
        if not m:
            problems.append(
                f"verdict-vocab: no verdict tuple assignment found in {qas_rel} — has the "
                f"vocabulary definition moved? update _QAS_VERDICT_ASSIGN_RE to follow it "
                f"(an unextractable producer is an unscanned producer, FC-003).")
        else:
            actual_qas = set(re.findall(r'"([^"]+)"', m.group(1)))
            if actual_qas != declared_qas:
                problems.append(
                    f"verdict-vocab: {qas_rel} emits {sorted(actual_qas)} but {VERDICT_TABLE_REL}"
                    f"'s qas row declares {sorted(declared_qas)} — producer and canonical table "
                    f"have drifted (FC-003; verify.py's exit-code contract and the trace stream "
                    f"consume these exact spellings).")

    # Mapping completeness: every LIVE verdict of both vocabularies appears exactly once, so a
    # new verdict cannot land without an explicit counterpart-or-(none) decision recorded.
    # Deliberately NOT gated on `mapping` being non-empty (QAS finding, 2026-07-29): an EMPTIED
    # mapping block must fail closed like the other two blocks — with `if mapping and ...` the
    # invariant evaporated exactly when the reconciliation was gone (deleting one line fired,
    # deleting all of them fired nothing). A missing block already problems above; an empty one
    # now reports every live verdict as unmapped. Mutation case: verdict_vocab_test V8.
    if declared_gate is not None and declared_qas is not None:
        left = [g for g, _ in mapping if g != "(none)"]
        right = [q for _, q in mapping if q != "(none)"]
        for side, seen, want in (("gate-log", left, declared_gate),
                                 ("qas", right, declared_qas)):
            dupes = sorted({v for v in seen if seen.count(v) > 1})
            if dupes:
                problems.append(
                    f"verdict-vocab: mapping block lists {side} verdict(s) {dupes} more than "
                    f"once — each live verdict maps exactly once.")
            missing = sorted(want - set(seen))
            extra = sorted(set(seen) - want)
            if missing:
                problems.append(
                    f"verdict-vocab: {side} verdict(s) {missing} are declared but absent from "
                    f"{VERDICT_TABLE_REL}'s mapping block — every live verdict needs an explicit "
                    f"counterpart or a deliberate '(none)' (the reconciliation is the point).")
            if extra:
                problems.append(
                    f"verdict-vocab: mapping block names {side} verdict(s) {extra} that no "
                    f"vocabulary row declares — a mapping over undeclared values is drift.")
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


def check_adr_refs(root: Path = REPO) -> list[str]:
    """Every ADR cited by a file in this repo must RESOLVE to an ADR file in this repo.

    WHY (the defect that caused this check, 2026-07-29). The loop layer was synced down from the
    producer project as CODE; its ADR was not synced with it. The result: five ADRs — 0002, 0003,
    0004, 0009, 0010 — were cited 32 times across shipped code (the bus, the prompt guard, the
    gates, trace.py, verify.py, the publish build) while `docs/decisions/` held only 0001 and
    0005-0008. Every one of those citations read as a promise of rationale that a reader of this
    repo could not follow. Nothing caught it, because the rule registry checks that a rule matches
    its canonical source and never asks whether the cited source EXISTS.

    This is the sync path's characteristic failure, not a one-off: a fresh bootstrap of the template
    is verified constantly, while the path that carries files INTO an existing project is the one
    with the install base and the one nothing tests (docs/strategies/test-the-upgrade-path-not-the-
    end-state.md). A dangling reference is the cheapest possible detector for it.
    SCOPE — deliberately narrow, to stay a fact rather than a taste:
      * only `ADR NNNN` and `docs/decisions/NNNN-*.md` forms are recognised;
      * `docs/status/verification/` is EXCLUDED — those are frozen historical records that must
        keep saying what was true when written, even after a file is renamed;
      * an ADR file is considered present if `docs/decisions/NNNN-*.md` matches, so ADRs may be
        renamed freely without tripping this.
    """
    decisions = root / "docs" / "decisions"
    if not decisions.is_dir():
        return []  # project hasn't adopted ADRs → skipped, not failed (house posture)
    present = {m.name[:4] for m in decisions.glob("[0-9][0-9][0-9][0-9]-*.md")}

    cite = re.compile(r"ADR\s+(\d{4})|docs/decisions/(\d{4})-")
    dangling: dict[str, set[str]] = {}
    for path in root.rglob("*"):
        if path.suffix not in (".py", ".md", ".json") or not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if rel.startswith((".git/", "docs/status/verification/", ".template-sync/")) \
                or "__pycache__" in rel:
            # .template-sync/ holds a CHECKOUT of the other repo (its own ADR series) — not ours.
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for m in cite.finditer(text):
            num = m.group(1) or m.group(2)
            if num not in present:
                dangling.setdefault(num, set()).add(rel)

    problems: list[str] = []
    for num in sorted(dangling):
        where = sorted(dangling[num])
        shown = ", ".join(where[:3]) + (f" (+{len(where) - 3} more)" if len(where) > 3 else "")
        problems.append(f"ADR {num} is cited by {len(where)} file(s) but docs/decisions/{num}-*.md "
                        f"does not exist — cited in: {shown}")
    return problems


def check_failure_classes(root: Path = REPO) -> list[str]:
    """Validate the failure-class registry (ADR 0014) — the program's spine may not lie.

    WHY: the registry's whole value is the four-way LINK (incident → class → check → executed
    teeth). A link that dangles turns the registry into prose — and the council review that
    shaped ADR 0014 found the cheapest attack on the entire program was quietly weakening an
    entry (flip `teeth` to null, or point `check` at something that no longer exists). So:
    an entry MAY say null — that is an honest OPEN/UNPROVEN item the retro surfaces — but a
    NAMED id must resolve, mechanically, or this check FAILS the build (the FC-005 lesson,
    applied to the file that exists because of it).

    Id namespace (the two forms ADR 0014 fixes):
      check-harness:<function>   → scripts/check-harness.py defines `def <function>(`
      <suite>:<token>            → bare suite name resolves to scripts/harness-gates/<suite>.py;
                                   a name containing '/' is a repo-relative path; either way the
                                   file must exist and contain <token> literally.
    `root` is a parameter (default: the real repo) so failure_classes_test.py can point the
    check at a mutated temp copy and prove every rule below can actually fire — the registry's
    own checker is not exempt from the teeth standard it enforces.
    Missing file = project hasn't adopted the registry → skipped, not failed (house posture)."""
    reg = root / "docs" / "harness" / "failure-classes.json"
    if not reg.is_file():
        return []
    try:
        data = json.loads(reg.read_text(encoding="utf-8"))
    except Exception as e:
        return [f"failure-classes: unreadable JSON ({e}) — the registry can no longer be trusted"]

    def _resolves(token: str) -> str | None:
        """None if `token` resolves; else the reason it doesn't."""
        if token.startswith("check-harness:"):
            fn = token.split(":", 1)[1]
            src = root / "scripts" / "check-harness.py"
            if not src.is_file():
                return "scripts/check-harness.py is missing"
            if f"def {fn}(" not in src.read_text(encoding="utf-8", errors="replace"):
                return f"check-harness.py defines no function {fn!r}"
            return None
        path_part, sep, case = token.rpartition(":")
        if not sep or not path_part or not case:
            return "id is not '<suite-or-path>:<token>' or 'check-harness:<function>'"
        rel = path_part if "/" in path_part else f"scripts/harness-gates/{path_part}.py"
        f = root / rel
        if not f.is_file():
            return f"file {rel} does not exist"
        if case not in f.read_text(encoding="utf-8", errors="replace"):
            return f"{rel} does not contain the token {case!r}"
        return None

    problems: list[str] = []
    seen_ids: set[str] = set()
    for i, e in enumerate(data.get("entries", [])):
        tag = f"failure-classes entry #{i} ({e.get('id', '?')})"
        eid = e.get("id")
        if not (isinstance(eid, str) and re.fullmatch(r"FC-\d{3}", eid)):
            problems.append(f"{tag}: 'id' must be FC-### — got {eid!r}")
        elif eid in seen_ids:
            problems.append(f"{tag}: duplicate id {eid} — ids are never reused")
        else:
            seen_ids.add(eid)
        inc = e.get("incident")
        if not isinstance(inc, dict):
            problems.append(f"{tag}: 'incident' object is missing")
        else:
            for field in ("date", "what", "evidence"):
                if not (isinstance(inc.get(field), str) and inc[field].strip()):
                    problems.append(f"{tag}: incident.{field} is missing or empty")
        if not (isinstance(e.get("class"), str) and e["class"].strip()):
            problems.append(f"{tag}: 'class' (the generalization) is missing — an incident "
                            f"without a class is a war story, not a registry entry")
        for field in ("check", "teeth"):
            tok = e.get(field)
            if tok is None:
                continue  # honest OPEN/UNPROVEN — surfaced by the retro, never a build failure
            if not isinstance(tok, str) or not tok.strip():
                problems.append(f"{tag}: '{field}' must be null or a resolvable id")
                continue
            why = _resolves(tok)
            if why:
                problems.append(f"{tag}: '{field}' = {tok!r} does not resolve — {why}. "
                                f"An entry may say null; it may never lie.")
        strat = e.get("strategy")
        if strat is not None and not (root / "docs" / "strategies" / f"{strat}.md").is_file():
            problems.append(f"{tag}: strategy card docs/strategies/{strat}.md does not exist")
    return problems


# ─────────────────────────────────────────────────────────────────────────────
# Evaluator-set ask-rule coverage — the seam between ADR 0011's two mechanisms.
#
# WHY: ADR 0011 protects the files that JUDGE the seat's work with two mechanisms that read two
# DIFFERENT lists. Mechanism 2 (the SessionStart tripwire and the manifest writer) reads the
# canonical `evaluator_set` in docs/harness/rule-owners.json. Mechanism 1 (attention — one the maintainer
# prompt on the honest tool path) is the Edit/Write `ask` entries in .claude/settings.json, typed
# out one line per path per verb. Both lists are maintained BY HAND, in two files, and until this
# check nothing compared them: when the maintainer widened the set from 9 to 12 paths, the settings
# entries were updated FROM MEMORY and happened to come out right.
#
# What a silent disagreement costs, in each direction:
#   * a path in the registry with no ask entry — the tripwire still watches it, but the prompt that
#     was supposed to make an evaluator edit a deliberate act never fires. The protection is gone
#     and the registry still reads as if it were there.
#   * an ask entry for a path the registry no longer declares — a line that LOOKS like coverage of
#     something nothing hashes any more. Stale enforcement reads exactly like live enforcement.
# This is the registry's own founding lesson (declaring a canonical source is not enough when
# nothing checks) applied to the registry's most security-relevant block.
#
# Mutation-proven by scripts/harness-gates/rule_owners_test.py: E1-E3 are the discriminators (stub
# this function to `return []` and all three go red), E4-E6 guard posture and the live files. Run
# that suite after changing this check.
# ─────────────────────────────────────────────────────────────────────────────

#: Where mechanism 1 lives. Deliberately ONLY the shared, committed settings file:
#: .claude/settings.local.json is machine-local and untracked, so an ask-rule declared there
#: covers one laptop and travels to nobody — counting it would let the shared file go bare while
#: this check reported full coverage.
EVALUATOR_SETTINGS_REL = ".claude/settings.json"

#: A repo-rooted Edit()/Write() permission rule — `Edit(/scripts/check-harness.py)`. The leading
#: slash is what separates an evaluator-set entry from the other file rules in the same `ask`
#: list, which are glob-rooted by nature (`Edit(**/.env)`, `Write(**/*.secrets*)`). That
#: convention is the ONLY thing making the reverse direction (a stale entry) detectable, so a
#: deliberate non-evaluator rule must be written glob-rooted or it will be reported here.
_ASK_FILE_RULE_RE = re.compile(r"(Edit|Write)\((/[^)]*)\)")


def _evaluator_ask_arg(path: str) -> str:
    """The exact permission-rule ARGUMENT settings.json must use for one evaluator_set path.

    The registry writes repo-relative paths and marks a directory with a trailing slash
    (`scripts/harness-gates/`); the permission layer wants a repo-rooted path and spells
    "everything under here, recursively" as `**`. So the two syntaxes differ and the mapping is:
        scripts/harness-gates/   -> /scripts/harness-gates/**
        scripts/check-harness.py -> /scripts/check-harness.py
    Keep this the inverse of _evaluator_ask_path() below.
    """
    return f"/{path}**" if path.endswith("/") else f"/{path}"


def _evaluator_ask_path(arg: str) -> str:
    """Inverse of _evaluator_ask_arg(): a permission-rule argument back to a registry path."""
    path = arg.lstrip("/")
    return path[:-2] if path.endswith("/**") else path


def check_evaluator_ask_rules(root: Path = REPO) -> list[str]:
    """Prove ADR 0011's two hand-maintained lists still name the same files.

    FAILS in BOTH directions (a one-directional check would still let the set drift):
      1. a path declared in `evaluator_set` that has no `Edit(...)` AND `Write(...)` entry in
         .claude/settings.json's ask list — reported per missing verb, because covering a path for
         Edit but not Write leaves the whole prompt one tool call away from never firing;
      2. a repo-rooted `Edit(...)`/`Write(...)` ask entry naming a path the registry no longer
         declares — the stale-coverage direction.

    NOT checked here, on purpose: whether the paths exist on disk (the tripwire's job, and a path
    may legitimately be declared before the file lands) and whether the ask list is a boundary
    (it is not — ADR 0011 says so plainly; Bash bypasses Edit/Write rules with the sandbox off).

    Skipped, not failed, when the project has not adopted the pattern — no registry or no
    `evaluator_set` block (house posture, as in check_rule_owners / check_failure_classes). An
    UNREADABLE file is the opposite: a settings.json that does not parse carries no permission
    rules at all, so it is reported rather than skipped.

    A MISSING settings.json IS REPORTED, NOT SKIPPED, ONCE AN EVALUATOR SET IS DECLARED (rank-9
    round-2 review, 2026-07-29). The order of the two tests below is the whole finding: reading
    the settings file first meant deleting it turned every problem into a skip, and the summary
    line printed "✓ evaluator set: every declared path has Edit+Write ask-rules" for a repo whose
    permission file was GONE — mechanism 1 reported as intact by its own absence. A repo that
    declares an evaluator set and has no permission file is not a non-adopter; it is an adopter
    missing half of ADR 0011. (No registry / no `evaluator_set` is still a real skip: nothing has
    been claimed, so there is nothing to be missing.)

    `root` is a parameter (default: the real repo) so the mutation suite can drive synthetic
    corpora without ever writing to the live permission file.
    """
    reg_path = root / "docs" / "harness" / "rule-owners.json"
    settings_path = root / EVALUATOR_SETTINGS_REL
    if not reg_path.is_file():
        return []
    try:
        registry = json.loads(reg_path.read_text(encoding="utf-8"))
    except Exception as e:
        return [f"evaluator-ask: could not read docs/harness/rule-owners.json: {e}"]

    declared = registry.get("evaluator_set")
    if isinstance(declared, dict):
        declared = declared.get("paths")
    if not (isinstance(declared, list) and declared
            and all(isinstance(p, str) for p in declared)):
        return []  # ADR 0011 not adopted here

    if not settings_path.is_file():
        return [f"evaluator-ask: docs/harness/rule-owners.json declares an evaluator_set "
                f"({len(declared)} path(s)) but there is no {EVALUATOR_SETTINGS_REL} — ADR 0011's "
                f"mechanism 1 (the Edit/Write ask-prompt on the evaluator set) is not merely "
                f"unverifiable, it is ABSENT. Restore the file, or drop `evaluator_set` from the "
                f"registry if this project genuinely does not adopt ADR 0011"]

    # A FILE THAT DOES NOT PARSE AND A FILE WITH NO ask LIST ARE DIFFERENT FAULTS, and conflating
    # them sends the reader to the wrong place. The single `except Exception` used to report both as
    # "could not read … a settings file that does not parse grants no permission rules at all" — so
    # a perfectly valid settings.json that simply had no `permissions` key was described as
    # unparseable. That is the exact wording an adopter following the documented two-step setup would
    # hit, since the shipped settings example carries hooks and no permissions block
    # Same verdict either way — mechanism 1 is absent — but a different repair.
    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
    except Exception as e:
        return [f"evaluator-ask: {EVALUATOR_SETTINGS_REL} does not parse as JSON ({e}) — mechanism 1 "
                f"cannot be verified, and a settings file that does not parse grants no permission "
                f"rules at all. Fix the syntax"]
    try:
        ask = settings["permissions"]["ask"]
    except Exception:
        return [f"evaluator-ask: {EVALUATOR_SETTINGS_REL} parses, but has no permissions.ask list — "
                f"so the Edit/Write ask-prompt on the evaluator set is ABSENT, not merely "
                f"unverifiable. Add a `permissions.ask` array (see the shipped settings example) "
                f"with an Edit(...) and a Write(...) entry per declared path"]
    ask_entries = {a for a in ask if isinstance(a, str)}

    problems: list[str] = []
    expected_args = {_evaluator_ask_arg(p): p for p in declared}

    for arg, path in sorted(expected_args.items()):
        for verb in ("Edit", "Write"):
            entry = f"{verb}({arg})"
            if entry not in ask_entries:
                problems.append(
                    f"evaluator-ask: evaluator_set declares '{path}' but {EVALUATOR_SETTINGS_REL} "
                    f"has no \"{entry}\" in permissions.ask — add exactly that line, or the path "
                    f"is watched by the tripwire while its ADR 0011 mechanism-1 prompt never "
                    f"fires (the registry would still read as if it did)")

    for entry in sorted(ask_entries):
        m = _ASK_FILE_RULE_RE.fullmatch(entry)
        if not m:
            continue  # not a repo-rooted file rule — see _ASK_FILE_RULE_RE
        if m.group(2) not in expected_args:
            problems.append(
                f"evaluator-ask: {EVALUATOR_SETTINGS_REL} carries \"{entry}\" but the "
                f"evaluator_set in docs/harness/rule-owners.json no longer declares "
                f"'{_evaluator_ask_path(m.group(2))}' — remove that line, or restore the path to "
                f"the registry. A stale ask-rule reads exactly like live coverage of a file "
                f"nothing hashes any more")
    return problems


# --- ADR 0014 (D44): the propagation alarm ---------------------------------------
# The rank-9 evidence: elevation queues get specified, filled, and never drained — a
# stalled mechanism looks exactly like a quiet one. So a live queue item older than the
# window FAILS this check in the one place every session already reads. The two exits are
# honest: drain it (/librarian-drain) or record a dated decline ON the item. The window is
# a VALUE (env AOL_ELEVATION_MAX_AGE_DAYS); silence when the file is absent means "this
# project has not adopted the queue", not "all clear".
ELEVATION_QUEUE = REPO / "docs" / "harness" / "TEMPLATE-ELEVATION-QUEUE.md"
ELEVATION_MAX_AGE_DAYS = int(os.environ.get("AOL_ELEVATION_MAX_AGE_DAYS", "14"))


def check_elevation_queue() -> list[str]:
    """FAIL when the elevation queue holds live items older than the window (ADR 0014)."""
    if not ELEVATION_QUEUE.is_file():
        return []
    import datetime as _dt
    text = ELEVATION_QUEUE.read_text(errors="replace")
    # Only the LIVE half counts: everything before the "Elevated (done)" heading.
    live = re.split(r"(?mi)^#+.*elevated", text)[0]
    today = _dt.date.today()
    stale: list[str] = []
    for m in re.finditer(r"\b(\d{4}-\d{2}-\d{2})\b", live):
        line = live[:m.start()].rsplit("\n", 1)[-1] + live[m.start():].split("\n", 1)[0]
        if "elevation-ok" in line:
            continue  # dated, explicit decline — the honest exit that is not a drain
        try:
            age = (today - _dt.date.fromisoformat(m.group(1))).days
        except ValueError:
            continue
        if age > ELEVATION_MAX_AGE_DAYS:
            stale.append(f"{m.group(1)} ({age}d old)")
    if stale:
        return [(f"elevation queue: {len(stale)} live item(s) beyond the "
                 f"{ELEVATION_MAX_AGE_DAYS}-day window (oldest {sorted(stale)[0]}) — run "
                 f"/librarian-drain, or record a dated decline with 'elevation-ok' on the item "
                 f"(ADR 0014: a stalled mechanism must fail loudly, not sit quietly)")]
    return []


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
    learning = check_learning_health(skip_placeholder_findings=args.registries_only)
    away_queue = check_away_queue()
    elevation = check_elevation_queue()
    adr_refs = check_adr_refs()
    failure_classes = check_failure_classes()
    evaluator_ask = check_evaluator_ask_rules()
    ok = (not placeholders and not settings_ph and not registry
          and not rule_owners and not verdict_vocab and not model_ids and not knowledge
          and not learning and not away_queue and not adr_refs and not failure_classes
          and not evaluator_ask
          and not elevation)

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
            "adr_ref_problems": adr_refs,
            "failure_class_problems": failure_classes,
            "evaluator_ask_problems": evaluator_ask,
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
        print("  (If this IS the unfilled template, that's expected — harness adoption fills these.)")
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

    if elevation:
        print("✗ propagation alarm (ADR 0014-class):")
        for m in elevation:
            print(f"    {m}")
    elif ELEVATION_QUEUE.is_file():
        print("✓ elevation queue within its window")

    if adr_refs:
        print("✗ dangling ADR reference(s) — cited rationale that no longer resolves in this repo:")
        for m in adr_refs:
            print(f"    {m}")
    else:
        print("✓ every cited ADR resolves (or ADRs not adopted — skipped)")

    if failure_classes:
        print("✗ failure-class registry problems (an entry may say null; it may never lie):")
        for m in failure_classes:
            print(f"    {m}")
    else:
        print("✓ failure-class registry: every named check/teeth id resolves (or not adopted — skipped)")

    if evaluator_ask:
        print("✗ evaluator-set ask-rule drift (ADR 0011's two hand-maintained lists disagree):")
        for m in evaluator_ask:
            print(f"    {m}")
    else:
        print("✓ evaluator set: every declared path has Edit+Write ask-rules, and none are stale "
              "(or ADR 0011 not adopted — skipped)")

    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
