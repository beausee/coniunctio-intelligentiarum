# OPTIONAL learning module — see learning-system/README.md. Dormant by default.
"""
Config for the Learning System (OPTIONAL / DORMANT module).

One place for paths, chat sources, and the canonical model map. The CODE lives in
the repo (`learning-system/`); the DATA lives OUTSIDE the repo in a private vault
(personal + secret-bearing -> never committed). Override the data dir with
env LEARNING_DATA_DIR.

Nothing here runs on its own — it only supplies configuration to learning_manager.py
and scrub.py, which are themselves capture-only and gated behind confirmations.
"""
from pathlib import Path
import json
import os

REPO_ROOT = Path(__file__).resolve().parents[1]

# --- Data vault (OUTSIDE the repo) -----------------------------------------------
# A private **Obsidian vault**, a sibling of the project (not inside it). It holds
# the captured chats as Markdown notes plus the RAG index — the default, on-by-default
# project memory both the cloud and local orchestrator consult. Set LEARNING_DATA_DIR
# to point at it. The default below is a generic placeholder — there is no real path
# baked in; if the env var is unset the vault is created next to the repo. Point
# Obsidian at this same folder to browse/search the memory by hand.
DATA_DIR = Path(os.environ.get(
    "LEARNING_DATA_DIR",
    str(REPO_ROOT.parent / "Project-Memory.obsidian"),   # default — override via env LEARNING_DATA_DIR
))
RAW_CHATS = DATA_DIR / "Raw-Chats"
CURATED   = DATA_DIR / "Curated-Examples"
TRAINING  = DATA_DIR / "Training-Data"
REVIEWS   = DATA_DIR / "Weekly-Reviews"
RAG_INDEX = DATA_DIR / "RAG-Index"
STATE_FILE = DATA_DIR / ".learning-state.json"   # tracks what's been exported (incremental)
VAULT_DIRS = [RAW_CHATS, CURATED, TRAINING, REVIEWS, RAG_INDEX]   # RAW_CLOUD added below (B5)

# --- Multi-project vault: the shared commons (optional) ---------------------------
# the owner design 2026-07-19: ONE Obsidian vault serves all projects — each project's
# LEARNING_DATA_DIR points at its own subfolder (e.g. <vault>/Projects/<name>), which
# gives it its own Raw-Chats/Curated/RAG-Index (so per-project index files never
# clobber each other), while a vault-top Curated-Examples is the CROSS-PROJECT
# commons every project also indexes. Generalizable lessons are PUSHED (copied) to
# the commons; the project keeps its own copy (the training corpus wants both).
# Set LEARNING_COMMONS_DIR to that vault-top commons folder; unset = no commons root.
COMMONS_DIR = os.environ.get("LEARNING_COMMONS_DIR")

# --- RAG memory (ON by default) --------------------------------------------------
# The Raw-Chats corpus is embedded into RAG_INDEX so any orchestrator can query past
# context. Implemented by rag.py (index/query) against an OpenAI-compatible
# /v1/embeddings endpoint your local runtime serves at LOCAL_LLM_BASE_URL.
# Default embedder is a small, fast, widely-available local model; override via env
# LEARNING_EMBED_MODEL if you serve a different one. Use the exact id your runtime shows.
EMBED_MODEL = os.environ.get("LEARNING_EMBED_MODEL", "nomic-embed-text-v1.5")
RAG_ENABLED = os.environ.get("LEARNING_RAG_ENABLED", "1") != "0"   # default on
# Endpoint the embedder is served on (shared with the relay; same default).
LOCAL_LLM_BASE_URL = os.environ.get("LOCAL_LLM_BASE_URL", "http://localhost:1234/v1")
LOCAL_LLM_API_KEY  = os.environ.get("LOCAL_LLM_API_KEY", "local")
# Chunking + retrieval knobs for rag.py.
RAG_CHUNK_CHARS   = 1200   # ~1 chunk per few paragraphs
RAG_CHUNK_OVERLAP = 200    # carry-over so context isn't cut mid-thought
RAG_TOP_K         = 6      # how many chunks query() returns by default

# --- Retrieval budget (memory-grafts B2) -----------------------------------------
# The MACHINERY that enforces these lives in rag.py and is harness mechanism; the NUMBERS
# below are this project's VALUES and are env-overridable, because what a corpus can afford
# to return depends on the corpus and on who is reading it (the harness-ownership design note).
#
# WHY A BUDGET AT ALL: `k` bounds the COUNT of chunks, not their SIZE. Six chunks of a
# verbose planning doc is several times the context of six chunks of ADR prose, so k alone
# lets recall silently inflate a seat's context — and this program's standing constraint is
# net-zero context. Measured at the time of writing: mean 1678 tokens returned per query
# (the canonical harness's hybrid eval record), so the default below is deliberately ABOVE
# the working range. A budget that binds on ordinary queries is a recall regression wearing
# a cost-control costume; this one exists to stop the tail, not to trim the median.
#
# WHOLE CHUNKS ONLY: an over-budget chunk is DROPPED, never truncated. A half-chunk is the
# worst of both — it still costs context and it can cut a thought (and, in a corpus that
# contains model-authored text, cut it somewhere that changes its meaning).
RAG_CHAR_BUDGET = int(os.environ.get("LEARNING_RAG_CHAR_BUDGET", "12000"))
# Per-source cap: how many of the returned chunks may come from any ONE source label. Stops
# one verbose root (usually `chats` or `planning`) from crowding out every other view of the
# answer. 0 disables the cap.
RAG_PER_SOURCE_CAP = int(os.environ.get("LEARNING_RAG_PER_SOURCE_CAP", "4"))
# Per-FILE cap: how many chunks may come from one DOCUMENT. Distinct from the source cap and
# found the hard way — on 2026-08-06 a single commons note occupied all three top slots of a
# query with three chunks of itself, pushing the correct answer out of the result set entirely
# and turning a passing golden case into a failing one. A source cap cannot see this: every
# one of those chunks was a legitimate, differently-ranked hit from an allowed source.
# One document answering six ways is one answer, not six. 0 disables.
RAG_PER_FILE_CAP = int(os.environ.get("LEARNING_RAG_PER_FILE_CAP", "2"))

# RAG source roots — each contributes its *.md files to the index, keyed by LABEL so paths
# from different roots never collide. Beyond the captured local-model chats (Raw-Chats), we
# ALSO index the in-repo decision/design corpus: the planning docs (incl. the 00-MASTER
# decision log), the ADRs, and the handoff mailbox — because that is where the highest-value
# context (the actual DECISIONS) lives, produced by the cloud orchestrator. Without this, a
# query like "have we decided X?" would only search chat history and miss the canonical answer.
#
# Safety: docs/ and .claude-sync/ are secret-free BY POLICY (no secrets ever committed there),
# so they're indexed as-is; Raw-Chats is already secret-scrubbed at capture time (scrub.py).
# A missing root (e.g. Raw-Chats before the first capture) is skipped, not an error.
# Override the whole list via env LEARNING_RAG_SOURCES (comma-separated `label:relpath`,
# relpath resolved against REPO_ROOT; an absolute path is used as-is).
def _rag_source_roots() -> list[tuple[str, Path]]:
    override = os.environ.get("LEARNING_RAG_SOURCES", "").strip()
    if override:
        roots: list[tuple[str, Path]] = []
        for spec in override.split(","):
            spec = spec.strip()
            if not spec or ":" not in spec:
                continue
            label, rel = spec.split(":", 1)
            p = Path(rel)
            roots.append((label.strip(), p if p.is_absolute() else REPO_ROOT / rel.strip()))
        return roots
    roots = [
        ("chats",     RAW_CHATS),                        # external vault (scrubbed at capture)
        ("curated",   CURATED),                          # this project's Curated-Examples (per-project copy)
        ("planning",  REPO_ROOT / "docs" / "planning"),  # design guide + 00-MASTER decision log
        ("decisions", REPO_ROOT / "docs" / "decisions"), # ADRs
        ("strategy",  REPO_ROOT / "docs" / "strategies"),# the strategy repertoire (the strategy-repertoire design note — the METHODS)
        ("handoff",   REPO_ROOT / ".claude-sync"),       # strategy ⇄ execution mailbox
    ]
    if COMMONS_DIR:                                      # vault-top cross-PROJECT commons (the owner design 2026-07-19)
        roots.append(("commons", Path(COMMONS_DIR)))
    return roots


def _with_quarantine(roots: list[tuple[str, Path]]) -> list[tuple[str, Path]]:
    """Guarantee the commons QUARANTINE shelf is indexed (Phase 4 / D13).

    Appended UNCONDITIONALLY — after the env override too, unlike `commons` above — because
    forgetting it is a silent failure of exactly the 2026-07-21 "silent capture" shape: a
    seat writes a lesson over MCP, `commons_write` reports success, and the note is never
    findable by anyone because its shelf was not a source root. A note nobody can retrieve
    is the same as a note never written, and nothing would say so.

    Kept here rather than in `scripts/commons/core.py` so there is ONE answer to "what does
    the index cover." Skipped when no vault is configured, or when the override already
    names a `quarantine` label (an explicit choice wins over this safety net).
    """
    if not COMMONS_DIR or any(label == "quarantine" for label, _ in roots):
        return roots
    quarantine = Path(os.environ.get(
        "LEARNING_QUARANTINE_DIR", str(Path(COMMONS_DIR).parent / "Quarantine")))
    return roots + [("quarantine", quarantine)]

def _with_atoms(roots: list[tuple[str, Path]]) -> list[tuple[str, Path]]:
    """Guarantee the per-project Atoms/ shelf is indexed (memory-grafts B3).

    Appended UNCONDITIONALLY — after the env override too, exactly like `quarantine` above
    and for the same reason: LEARNING_RAG_SOURCES is set as an explicit override in this
    project's settings, and a hand-edited override once silently dropped docs/strategies.
    Atoms are the ONLY route by which captured-session knowledge becomes retrievable (the
    raw shelves stay unindexed), so losing this root would silently sever memory from
    recall — the 2026-07-21 "silent capture" shape all over again, one layer up.
    An explicit `atoms` label in the override wins over this safety net."""
    if any(label == "atoms" for label, _ in roots):
        return roots
    return roots + [("atoms", DATA_DIR / "Atoms")]

RAG_SOURCE_ROOTS = _with_atoms(_with_quarantine(_rag_source_roots()))

# --- Chat sources on disk --------------------------------------------------------
# Paths where the local runtime stores conversation history. The local-runtime
# defaults below match a common local-model IDE setup; adjust for your own.
# Override with env LEARNING_CHATS_DIR. If unset, auto-detect the first EXISTING known
# location so a fresh clone captures instead of silently finding nothing.
#
# ⚠️ 2026-07-21 "silent capture" incident (a placeholder source returned [] and exited 0):
# this was hardcoded to ~/.local-runtime/conversations — a PLACEHOLDER path present on no
# machine. Because a missing source dir is SKIPPED, not an error, every project captured
# ZERO chats and reported success. The corpus silently never grew. Auto-detect + a loud
# guard in learning_manager.py fix it: a missing source is now reported, never swallowed.
def _detect_chats_dir() -> Path:
    """Resolve the local-runtime conversation dir: env override → first known location that
    actually exists → a sensible default the guard can then report as missing."""
    env = os.environ.get("LEARNING_CHATS_DIR")
    if env:
        return Path(env)
    candidates = [
        Path.home() / ".lmstudio" / "conversations",              # LM Studio (verified 2026-07-21)
        Path.home() / ".cache" / "lm-studio" / "conversations",
        Path.home() / ".ollama" / "conversations",
    ]
    return next((c for c in candidates if c.exists()), candidates[0])

LOCAL_RUNTIME_CONVERSATIONS = _detect_chats_dir()

# --- Cloud orchestrator transcripts (memory-grafts B5) ----------------------------
# Claude Code writes one JSONL per session under ~/.claude/projects/<slugged-cwd>/. That
# location and format are INTERNAL and may change without notice, so everything that reads
# them degrades loudly rather than silently returning nothing. Verified 2026-08-06 —
# your dated platform-capability notes (30-day freshness window).
#
# RETENTION IS A CLOCK, NOT A SETTING WE CONTROL: `cleanupPeriodDays` defaults to 30 and is
# unset on this machine, so transcripts older than that are deleted by the CLI itself. A raw
# preservation copy is parked outside the vault (see CLOUD_ARCHIVE) precisely because of it.
CLOUD_TRANSCRIPTS = Path(os.environ.get(
    "LEARNING_CLOUD_TRANSCRIPTS", str(Path.home() / ".claude" / "projects")))
CLOUD_ARCHIVE = Path(os.environ.get(
    "LEARNING_CLOUD_ARCHIVE", str(Path.home() / ".claude" / "transcript-archive")))

# WHERE CLOUD CAPTURES LAND — deliberately NOT an indexed root.
# `Raw-Chats/` is in RAG_SOURCE_ROOTS, so anything written there is retrievable by every seat
# on the next index. Cloud transcripts are the highest-risk corpus we have (see the payload
# policy below), so their L0 is STORED for audit and future distillation but is NOT part of
# the retrieval corpus. B3's distilled atoms are what earn a place in the index — a short,
# cited, reviewed artifact rather than a raw session. Until then, a scrubber defect cannot
# reach a model through recall, only through a human opening the file.
RAW_CLOUD = DATA_DIR / "Raw-Cloud"

# WHICH PAYLOADS ARE CAPTURED AT ALL — defence in depth ahead of scrubbing.
# A transcript carries four kinds of content and they are NOT equally worth the risk:
#   text            the conversation itself                    — captured
#   thinking        the seat's reasoning                       — captured (local vault only)
#   tool_use        commands and arguments, incl. whole files being WRITTEN   — summarised
#   tool_result     command output, incl. whole files being READ              — summarised
# plus `file-history-snapshot` / `file-history-delta` records, which are literal file bodies
# and are skipped outright.
#
# "Summarised" means the tool NAME and the payload SIZE are kept; the payload is not. That is
# the difference between a corpus that describes what a session did and one that contains
# every byte the session touched. The scrubber is the SECOND line of defence — the first is
# not collecting what we do not need. Set LEARNING_CLOUD_FULL_TOOLS=1 to capture the payloads
# too; that is a deliberate widening and it takes a security-gate review, not a flag flip.
CLOUD_CAPTURE_TOOL_PAYLOADS = os.environ.get("LEARNING_CLOUD_FULL_TOOLS", "0") == "1"
CLOUD_CAPTURE_THINKING = os.environ.get("LEARNING_CLOUD_THINKING", "1") != "0"
# Kill switch, same shape as AOL_TRACE=0 — one variable, honoured by the hook and the CLI.
CLOUD_CAPTURE_ENABLED = os.environ.get("LEARNING_CLOUD_CAPTURE", "1") != "0"
IDE_SESSIONS               = Path.home() / ".continue" / "sessions"   # optional secondary source
# Env-overridable, defaulting to the STANDARD VS Code dir — a hardcoded editor-build path is a
# machine fingerprint (found by the v0.8.0 second-eyes review). Insiders users set the env var.
IDE_PLUGIN_DIR             = Path(os.environ.get("LEARNING_IDE_PLUGIN_DIR",
    str(Path.home() / "Library/Application Support/Code/User/globalStorage/local-runtime-plugin")))

# --- Canonical model map (read from the repo so this stays in sync) ---------------
def model_map() -> dict:
    """role-bucket -> model id, from the repo's model-roles.json (single source of truth).

    Keeps this module model-agnostic: ids are never hardcoded here, they are read
    from model-roles.json at runtime. The fallback uses generic placeholders.
    """
    try:
        models = json.loads((REPO_ROOT / "model-roles.json").read_text())["local"]["models"]
        return {k: v["id"] for k, v in models.items()}
    except Exception:
        # TODO: model-roles.json is the single source of truth; this fallback only
        # keeps the module runnable if it is missing.
        return {"coder": "[CODER_MODEL]", "reasoner": "[SECURITY_FALLBACK_MODEL]",  # placeholder-ok
                "reasoner_plus": "[REVIEWER_MODEL]", "heavy": "[SECURITY_MODEL]"}  # placeholder-ok

# Curation tag -> which model the example trains.
# NOTE: in model-roles.json the MAIN review/planning critic is `reasoner_plus`
# (the reviewer model); `reasoner` is the small security FALLBACK. Train reasoning on
# the main critic, not the fallback.

# --- Training readiness (training is ON HOLD — this only NOTIFIES) ----------------
CURATED_THRESHOLD_PER_MODEL = 150   # notify when a model has this many curated examples
# (REVIEW_INTERVAL_DAYS / TRAINING_BACKSTOP_DAYS removed 2026-07-21 audit — defined but read
#  nowhere; they belong to the not-yet-built curation/training phases. Re-add when those land.)

# Secret scrubbing toggle.
#   True  = scrub secrets before writing to the vault (default).
#   False = store chats RAW. The vault is local & private, so this is safe on disk —
#           the real reason to keep scrubbing ON is the "through the cloud" path: when
#           curated chats are later fed back to a cloud orchestrator, scrubbing
#           stops secrets reaching an external server. The owner's call.
SCRUB_SECRETS = True

# PII scrubbing toggle (emails + North-American phone numbers).
#   Defense-in-depth for the "through the cloud" egress path — the day curated chats are
#   fed back to a cloud model, this stops personal emails/phones leaving the machine. Names
#   are NOT auto-redacted (needs NER; would corrupt training data) — accepted in the local
#   private vault. The owner's call. Keep in sync with scrub.PII_PATTERNS.
SCRUB_PII = True

# Files in the repo whose secret VALUES are scrubbed out of captured chats (when on).
# Configurable list — point this at whatever holds real secrets in YOUR project
# (e.g. a dotenv file, a build-config file). Generic defaults below; edit for your stack.
# TODO: list your project's real secret-bearing files here.
SECRET_SOURCE_FILES = [
    REPO_ROOT / ".env",
    REPO_ROOT / ".env.local",
    REPO_ROOT / "config" / "secrets.config",
]
# Also scrub captured chats against the local-only `secrets/` store (git-ignored
# credential mirror), so a chat that echoes a REAL credential is redacted by exact match,
# not merely by pattern. Mirrors the bus scrubber (scripts/bus/core._scrub_outbound) so
# both entry points to the corpus enforce the same known-value list.
_secrets_dir = REPO_ROOT / "secrets"
if _secrets_dir.is_dir():
    SECRET_SOURCE_FILES += sorted(p for p in _secrets_dir.iterdir() if p.is_file())
