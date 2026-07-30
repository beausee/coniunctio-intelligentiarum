#!/usr/bin/env python3
# Learning module — Obsidian RAG memory. See learning-system/README.md.
# Dormant until LEARNING_DATA_DIR points at a real corpus — the same wording config.py and scrub.py
# use. ("ON by default" here contradicted both of them: what is on by default is the PROJECT's
# intent to use recall, not this module, which does nothing without a wired vault.)
"""
rag.py — index and query the project's RAG memory.

WHAT THIS IS
  The default, on-by-default memory layer. It turns the captured chat corpus
  (Markdown notes under the Obsidian vault's Raw-Chats/, produced by
  learning_manager.py) into a searchable index, so any orchestrator — Claude Code
  OR a local-LLM stand-in — can ask "have we discussed/decided/done this before?"
  and get the most relevant prior context back.

HOW IT WORKS
  index()  walks every root in config.RAG_SOURCE_ROOTS — the captured chats (Raw-Chats)
           AND the in-repo decision/design corpus (docs/planning incl. the 00-MASTER
           decision log, docs/decisions ADRs, .claude-sync handoff) — splits each note
           into overlapping chunks, embeds each via the local OpenAI-compatible
           /v1/embeddings endpoint (config.EMBED_MODEL on config.LOCAL_LLM_BASE_URL), and
           writes vectors to RAG_INDEX/index.json. Each chunk records its SOURCE label so a
           query can tell a decision doc from a chat. This is the key point: the highest-value
           context (decisions) lives in the repo docs, not just chat history.
  query(q) embeds the question the same way and returns the top-K chunks by cosine
           similarity. No re-embedding of unchanged notes (tracked by file mtime).

  Dependency-free on purpose (stdlib only: urllib + math) so it runs anywhere the
  rest of the template does — no numpy/openai/requests needed.

USAGE
  python3 learning-system/rag.py index            # (re)build the index from Raw-Chats/
  python3 learning-system/rag.py query "how did we handle auth refresh?"
  python3 learning-system/rag.py query "..." --k 8 --json

NOTE
  The embeddings endpoint is the one knob to confirm per machine: set EMBED_MODEL to
  the exact id your runtime shows, and LOCAL_LLM_BASE_URL if it isn't the default.
  If your runtime is not OpenAI-compatible, adapt _embed() only.
"""
from __future__ import annotations
import argparse
import json
import math
import urllib.request
from pathlib import Path

import config

INDEX_FILE = config.RAG_INDEX / "index.json"


# ---------- embeddings ----------------------------------------------------------
def endpoint_problem() -> str | None:
    """Why the embeddings endpoint is unusable, or None if it looks usable.

    WHY THIS EXISTS (2026-07-29). Every other "not set up yet" condition here exits cleanly and
    says so — RAG_ENABLED=0 prints "RAG disabled", an empty corpus prints "no notes found". An
    UNCONFIGURED ENDPOINT was the one gap, and it surfaced as a raw urllib traceback
    (`ValueError: unknown url type: '[LOCAL_ENDPOINT]/embeddings'`) that reads like a crash in the
    RAG layer rather than "this project has not wired a local model yet". That is the normal state
    of the UNFILLED TEMPLATE, where .claude/settings.json deliberately holds the [LOCAL_ENDPOINT]
    placeholder until harness adoption fills it — note the settings value OVERRIDES config.py's
    working localhost default, so the fallback never applies.

    This only reports a MISCONFIGURED URL. A configured-but-unreachable endpoint still raises from
    _embed(), which is correct and deliberate: "you have not set this up" and "your runtime is
    down" are different answers and must not be flattened into one message.
    """
    url = (config.LOCAL_LLM_BASE_URL or "").strip()
    if not url:
        return "LOCAL_LLM_BASE_URL is empty"
    if url.startswith("["):
        return (f"LOCAL_LLM_BASE_URL is still the unfilled placeholder {url!r} — this is expected "
                f"in the template; run harness adoption (or set the env var) to wire a local runtime")
    if not url.startswith(("http://", "https://")):
        return f"LOCAL_LLM_BASE_URL is not an http(s) URL: {url!r}"
    return None


def _embed(texts: list[str]) -> list[list[float]]:
    """Embed a batch of strings via the local /v1/embeddings endpoint.

    Returns one vector per input, in order. Raises on transport/HTTP errors so the
    caller can surface a clear message (the endpoint being down is the #1 cause).
    Adapt ONLY this function if your runtime is not OpenAI-compatible.
    """
    if not texts:
        return []
    payload = json.dumps({"model": config.EMBED_MODEL, "input": texts}).encode()
    req = urllib.request.Request(
        f"{config.LOCAL_LLM_BASE_URL.rstrip('/')}/embeddings",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {config.LOCAL_LLM_API_KEY}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.loads(resp.read())
    # OpenAI shape: {"data": [{"embedding": [...]}, ...]} — preserve input order.
    return [row["embedding"] for row in sorted(data["data"], key=lambda r: r.get("index", 0))]


def _cosine(a: list[float], b: list[float]) -> float:
    """Cosine similarity of two equal-length vectors (0 if either is degenerate)."""
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


# ---------- chunking ------------------------------------------------------------
def _chunk(text: str) -> list[str]:
    """Split text into overlapping windows of config.RAG_CHUNK_CHARS.

    Overlap (RAG_CHUNK_OVERLAP) keeps a thought from being severed at a boundary so
    retrieval still finds it. Whitespace-only chunks are dropped.
    """
    size, overlap = config.RAG_CHUNK_CHARS, config.RAG_CHUNK_OVERLAP
    step = max(1, size - overlap)
    out = []
    for start in range(0, max(1, len(text)), step):
        piece = text[start:start + size].strip()
        if piece:
            out.append(piece)
        if start + size >= len(text):
            break
    return out


# ---------- index ---------------------------------------------------------------
def _collect_notes() -> list[tuple[str, Path]]:
    """Gather (file_key, path) for every *.md across all config.RAG_SOURCE_ROOTS.

    file_key = "<label>::<relpath>" so notes from different roots never collide and a query
    result can show which source (chat vs decision doc) it came from. Missing roots are
    skipped (e.g. Raw-Chats before the first capture).
    """
    out: list[tuple[str, Path]] = []
    for label, root in config.RAG_SOURCE_ROOTS:
        if not root.exists():
            continue
        for note in sorted(root.rglob("*.md")):
            out.append((f"{label}::{note.relative_to(root)}", note))
    return out


def index(rebuild: bool = False) -> int:
    """(Re)build the RAG index from ALL source roots. Returns the number of chunks indexed.

    Honors config.RAG_ENABLED (env LEARNING_RAG_ENABLED=0 disables RAG): returns 0 without
    building when disabled, so the documented off-switch is real (it was previously inert).

    Incremental: notes whose mtime is unchanged since the last run keep their existing
    vectors (embedding is the slow/expensive step). Pass rebuild=True to force-redo all.
    """
    if not config.RAG_ENABLED:
        print("RAG disabled (LEARNING_RAG_ENABLED=0) — skipping index.")
        return 0
    if (why := endpoint_problem()):
        print(f"RAG not wired — skipping index: {why}")
        return 0
    config.RAG_INDEX.mkdir(parents=True, exist_ok=True)
    prior = {}
    if INDEX_FILE.exists() and not rebuild:
        for rec in json.loads(INDEX_FILE.read_text()).get("chunks", []):
            prior.setdefault(rec["file"], []).append(rec)

    notes = _collect_notes()
    if not notes:
        roots = ", ".join(str(r) for _, r in config.RAG_SOURCE_ROOTS)
        print(f"No .md notes found in any source root ({roots}). "
              f"Add planning docs or run `learning_manager.py capture` first.")
        return 0

    chunks: list[dict] = []
    reused = embedded = 0
    for file_key, note in notes:
        mtime = note.stat().st_mtime
        cached = prior.get(file_key)
        if cached and all(c.get("mtime") == mtime for c in cached):
            chunks.extend(cached)            # unchanged note → reuse vectors
            reused += len(cached)
            continue
        pieces = _chunk(note.read_text(errors="replace"))
        vectors = _embed(pieces)
        source = file_key.split("::", 1)[0]
        for i, (piece, vec) in enumerate(zip(pieces, vectors)):
            chunks.append({"file": file_key, "source": source, "chunk": i,
                           "mtime": mtime, "text": piece, "vector": vec})
        embedded += len(pieces)

    INDEX_FILE.write_text(json.dumps(
        {"model": config.EMBED_MODEL, "chunks": chunks}, ensure_ascii=False))
    print(f"Indexed {len(chunks)} chunks from {len(notes)} notes "
          f"({embedded} embedded, {reused} reused) -> {INDEX_FILE}")
    return len(chunks)


# ---------- query ---------------------------------------------------------------
def query(question: str, k: int | None = None) -> list[dict]:
    """Return the top-k indexed chunks most similar to `question`.

    Each result: {score, file, chunk, text}. Empty list if the index is missing
    (caller should run `index` first).
    """
    if not config.RAG_ENABLED:
        return []
    k = k or config.RAG_TOP_K
    if not INDEX_FILE.exists():
        return []
    chunks = json.loads(INDEX_FILE.read_text()).get("chunks", [])
    if not chunks:
        return []
    qvec = _embed([question])[0]
    scored = (
        {"score": _cosine(qvec, c["vector"]),
         "source": c.get("source", c["file"].split("::", 1)[0] if "::" in c["file"] else ""),
         "file": c["file"], "chunk": c["chunk"], "text": c["text"]}
        for c in chunks
    )
    return sorted(scored, key=lambda r: r["score"], reverse=True)[:k]


# ---------- CLI -----------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description="RAG memory — index and query the captured corpus.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    pi = sub.add_parser("index", help="(re)build the index from Raw-Chats/")
    pi.add_argument("--rebuild", action="store_true", help="re-embed every note (ignore the mtime cache)")
    pq = sub.add_parser("query", help="search the corpus")
    pq.add_argument("question")
    pq.add_argument("--k", type=int, default=None, help=f"results to return (default {config.RAG_TOP_K})")
    pq.add_argument("--json", action="store_true", help="emit JSON instead of human text")
    args = ap.parse_args()

    if args.cmd == "index":
        index(rebuild=args.rebuild)
        return 0

    # Checked HERE rather than inside query(): query() signals "nothing found" with an empty list,
    # and main() renders that as "No results". Letting a misconfigured endpoint fall through would
    # make "the corpus has no answer" and "the corpus could not be consulted" print identically —
    # the one confusion this layer must never create (docs/strategies/no-unfalsifiable-confirmation.md).
    if (why := endpoint_problem()):
        print(f"RAG not wired — cannot answer this query: {why}")
        return 2

    hits = query(args.question, k=args.k)
    if args.json:
        print(json.dumps(hits, ensure_ascii=False, indent=2))
        return 0
    if not hits:
        print("No results — is the index built? Run `rag.py index`.")
        return 0
    for h in hits:
        print(f"\n[{h['score']:.3f}] {h['file']} #{h['chunk']}")
        snippet = h["text"][:500] + ("…" if len(h["text"]) > 500 else "")
        print(snippet)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
