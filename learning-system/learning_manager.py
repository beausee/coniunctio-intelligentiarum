#!/usr/bin/env python3
# OPTIONAL learning module — see learning-system/README.md. Dormant by default.
"""
learning_manager.py — the Learning System's main CLI (OPTIONAL / DORMANT module).

Captures local-model chats, scrubs secrets, and stores them as Markdown in a private
vault so a corpus accumulates (for RAG now, and possibly fine-tuning later).

Phase 1 (this file): CAPTURE.
  status   — what's in the vault + sources + training-readiness (training is ON HOLD)
  capture  — export NEW / updated chats since last run (asks to confirm)
  backfill — export ALL existing chats (asks to confirm)

Later phases add: rag (index/query), review (weekly curation), prep (training data),
train (fine-tuning — wired but DORMANT). The data dir is OUTSIDE the repo; see config.py.

Run:  python3 learning-system/learning_manager.py <status|capture|backfill> [--yes]
"""
from __future__ import annotations
import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import config
import scrub

# Source tag for chats captured from the local runtime's conversation store.
SOURCE_LOCAL_RUNTIME = "local-runtime"


# ---------- vault + state -------------------------------------------------------
def ensure_dirs() -> None:
    for d in config.VAULT_DIRS:
        d.mkdir(parents=True, exist_ok=True)


def load_state() -> dict:
    if config.STATE_FILE.exists():
        try:
            return json.loads(config.STATE_FILE.read_text())
        except Exception:
            pass
    return {"exported": {}}  # exported[source][id] = source-file mtime


def save_state(state: dict) -> None:
    config.STATE_FILE.write_text(json.dumps(state, indent=2))


# ---------- local-runtime conversation parsing ----------------------------------
# NOTE: the exact on-disk schema is local-runtime-specific. The parser below assumes
# a common shape: a JSON file with a "messages" list, each message either flat
# {role, content} or nesting the selected version under versions[currentlySelected].
# TODO: adapt the field names below to your local runtime's export format.
def _content_text(c) -> str:
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "\n".join(p.get("text", "") for p in c if isinstance(p, dict))
    return ""


def _message(m: dict) -> tuple[str, str]:
    """Return (role, text). Some runtimes nest role+content inside versions[currentlySelected]."""
    versions = m.get("versions")
    if isinstance(versions, list) and versions:
        idx = m.get("currentlySelected", len(versions) - 1)
        v = versions[idx] if isinstance(idx, int) and 0 <= idx < len(versions) else versions[-1]
        if isinstance(v, dict):
            return v.get("role", "?"), _content_text(v.get("content"))
    return m.get("role", "?"), _content_text(m.get("content"))  # fallback: flat {role, content}


def parse_conversation(path: Path) -> dict | None:
    """Parse one conversation JSON file into a normalized chat dict, or None if empty."""
    try:
        j = json.loads(path.read_text(errors="replace"))
    except Exception:
        return None
    raw = j.get("messages") or []
    msgs = []
    for m in raw:
        role, text = _message(m)
        if text.strip():
            msgs.append({"role": role, "text": text})
    if not msgs:
        return None
    created = j.get("createdAt")
    try:
        # createdAt assumed to be epoch milliseconds; adjust if your runtime differs.
        created_iso = datetime.fromtimestamp(created / 1000, tz=timezone.utc).isoformat() if created else ""
    except Exception:
        created_iso = ""
    lm = j.get("lastUsedModel")
    model = lm.get("identifier") if isinstance(lm, dict) else (lm or "?")
    return {
        "source": SOURCE_LOCAL_RUNTIME,
        "id": path.stem.replace(".conversation", ""),
        "name": j.get("name") or "Untitled",
        "model": model,
        "created": created_iso,
        "system": j.get("systemPrompt") or "",
        "messages": msgs,
        "src_path": str(path),
        "mtime": path.stat().st_mtime,
    }


# ---------- cloud orchestrator transcripts (memory-grafts B5) -------------------
# Claude Code writes one JSONL per session under ~/.claude/projects/<slugged-cwd>/. The
# format is INTERNAL to the CLI and can change without notice, so every assumption here is
# defensive and every failure is REPORTED rather than swallowed: a capture that silently
# finds nothing is indistinguishable from a machine with no sessions, and this project has
# already paid for that exact shape once (the 2026-07-21 silent-capture incident, where a
# placeholder path meant every project captured zero chats and reported success).
#
# Verified against the real format 2026-08-06 — see
# your dated platform-capability notes

SOURCE_CLOUD = "cloud-claude-code"

# Record types that carry conversation. Everything else in the stream — `mode`,
# `queue-operation`, `attachment`, `last-prompt`, `ai-title`, and crucially
# `file-history-snapshot` / `file-history-delta` (which are literal file bodies) — is
# skipped. Skipping is safe here in a way it is NOT for a guard's config: an unknown record
# type is counted and reported, so a format change shows up as a number, not as silence.
_CLOUD_CONVERSATION_TYPES = {"user", "assistant"}


def _cloud_blocks(content, stats: dict) -> list[str]:
    """Render one message's content blocks under the capture policy. Mutates `stats`.

    THE POLICY IS THE FIRST LINE OF DEFENCE, THE SCRUBBER IS THE SECOND. `tool_use` inputs
    carry whole files being written and `tool_result` carries whole files being read — that
    is where a credential actually lives in a transcript. By default we keep the tool's NAME
    and the payload's SIZE and drop the payload, which preserves what the session DID without
    storing every byte it touched. config.CLOUD_CAPTURE_TOOL_PAYLOADS widens it deliberately.
    """
    out: list[str] = []
    if isinstance(content, str):
        stats["text"] += 1
        return [content]
    if not isinstance(content, list):
        stats["unknown_content"] += 1
        return out
    for b in content:
        if not isinstance(b, dict):
            stats["unknown_content"] += 1
            continue
        kind = b.get("type")
        if kind == "text":
            stats["text"] += 1
            out.append(b.get("text", ""))
        elif kind == "thinking":
            if config.CLOUD_CAPTURE_THINKING:
                stats["thinking"] += 1
                out.append("*(reasoning)*\n" + (b.get("thinking") or ""))
            else:
                stats["thinking_skipped"] += 1
        elif kind == "tool_use":
            name = b.get("name", "?")
            size = len(json.dumps(b.get("input", {}), ensure_ascii=False))
            if config.CLOUD_CAPTURE_TOOL_PAYLOADS:
                stats["tool_use_full"] += 1
                out.append(f"`{name}` input:\n```\n{json.dumps(b.get('input', {}), indent=1)[:4000]}\n```")
            else:
                stats["tool_use_summarised"] += 1
                out.append(f"*(tool `{name}` called — {size} bytes of arguments, payload not captured)*")
        elif kind == "tool_result":
            size = len(json.dumps(b.get("content", ""), ensure_ascii=False))
            if config.CLOUD_CAPTURE_TOOL_PAYLOADS:
                stats["tool_result_full"] += 1
                out.append(f"tool result:\n```\n{str(b.get('content'))[:4000]}\n```")
            else:
                stats["tool_result_summarised"] += 1
                out.append(f"*(tool result — {size} bytes, payload not captured)*")
        elif kind == "image":
            # Known and deliberately dropped: a pasted screenshot is base64 payload with no
            # retrievable text. Counted under its own name so it stops inflating
            # `unknown_block` — a warning that fires on something we understand teaches
            # people to ignore the warning.
            stats["image_dropped"] += 1
        else:
            stats["unknown_block"] += 1
    return [t for t in out if t and t.strip()]


def parse_transcript(path: Path) -> dict | None:
    """Parse one Claude Code session JSONL into the normalized chat dict, or None if empty.

    Returns the same shape as parse_conversation() so everything downstream — scrubbing,
    markdown, state tracking — is shared rather than duplicated. Malformed lines are counted
    in `capture_stats` and surfaced by the caller; they are never a silent skip.
    """
    stats = {k: 0 for k in ("text", "thinking", "thinking_skipped", "tool_use_summarised",
                            "tool_use_full", "tool_result_summarised", "tool_result_full",
                            "unknown_block", "unknown_content", "bad_lines", "skipped_records",
                            "sidechain", "image_dropped")}
    msgs: list[dict] = []
    created = ""
    try:
        lines = path.read_text(errors="replace").splitlines()
    except Exception:
        return None
    for line in lines:
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except Exception:
            stats["bad_lines"] += 1
            continue
        if not isinstance(rec, dict):
            stats["bad_lines"] += 1
            continue
        if rec.get("type") not in _CLOUD_CONVERSATION_TYPES:
            stats["skipped_records"] += 1
            continue
        if not created:
            created = rec.get("timestamp", "") or ""
        msg = rec.get("message")
        if not isinstance(msg, dict):
            stats["unknown_content"] += 1
            continue
        if rec.get("isSidechain"):
            stats["sidechain"] += 1
        parts = _cloud_blocks(msg.get("content"), stats)
        if parts:
            msgs.append({"role": rec.get("type", "?"), "text": "\n\n".join(parts)})
    if not msgs:
        return None
    return {
        "source": SOURCE_CLOUD,
        "id": path.stem,
        "name": f"Claude Code session {path.stem[:8]}",
        "model": "claude-code",
        "created": created[:19] if created else "",
        "system": "",
        "messages": msgs,
        "src_path": str(path),
        "mtime": path.stat().st_mtime,
        "capture_stats": stats,
    }


def _project_slug(repo_root: Path) -> str:
    """The directory name Claude Code derives from a working directory.

    Observed rule (2026-08-06): non-alphanumerics become '-'. Derived rather than hardcoded
    so the capture follows the repo instead of a path baked in at write time — the 2026-07-21
    incident was exactly a hardcoded path that existed on no machine.
    """
    return re.sub(r"[^A-Za-z0-9]", "-", str(repo_root))


def gather_cloud(state: dict, only_new: bool) -> list[dict]:
    """Collect NEW/updated Claude Code transcripts for THIS project.

    Loud on every failure mode a caller could otherwise mistake for "nothing to do":
    a missing transcript root, a project directory that does not exist, and zero files
    are each reported distinctly.
    """
    chats: list[dict] = []
    root = config.CLOUD_TRANSCRIPTS
    if not root.exists():
        print(f"[cloud] transcript root does not exist: {root} — capturing nothing. "
              f"If the CLI moved it, update LEARNING_CLOUD_TRANSCRIPTS and refresh "
              f"your dated platform-capability notes")
        return chats
    proj = root / _project_slug(config.REPO_ROOT)
    if not proj.exists():
        print(f"[cloud] no transcript directory for this project ({proj.name}) under {root}. "
              f"Either this project has no sessions yet, or the slug rule changed.")
        return chats
    files = sorted(proj.glob("*.jsonl"))
    if not files:
        print(f"[cloud] {proj.name} exists but holds no .jsonl transcripts — nothing to capture.")
        return chats
    seen = state["exported"].get(SOURCE_CLOUD, {})
    for f in files:
        if only_new and seen.get(f.stem) == f.stat().st_mtime:
            continue
        chat = parse_transcript(f)
        if chat:
            chats.append(chat)
    print(f"[cloud] {len(files)} transcript(s) in {proj.name}; {len(chats)} new/updated to capture.")
    return chats


# ---------- write to vault ------------------------------------------------------
def to_markdown(chat: dict, redactions: int) -> str:
    fm = [
        "---",
        f"source: {chat['source']}",
        f"conversation_id: {chat['id']}",
        f"model: {chat['model']}",
        f"created: {chat['created']}",
        f"messages: {len(chat['messages'])}",
        f"redactions: {redactions}",
        "tags: [raw-chat]",
    ]
    # Capture provenance, per note. Without this, a note carrying "0 redactions" is
    # ambiguous between "nothing to redact" and "the scrubber did not run", and a note
    # captured under a widened tool-payload policy looks identical to one captured under
    # the safe default. Both distinctions matter when a human later reviews the shelf.
    stats = chat.get("capture_stats")
    if stats:
        fm += [
            f"capture_policy: tool_payloads={'full' if config.CLOUD_CAPTURE_TOOL_PAYLOADS else 'summarised'}"
            f" thinking={'on' if config.CLOUD_CAPTURE_THINKING else 'off'}",
            f"scrubbed: {'yes' if config.SCRUB_SECRETS else 'NO'}",
            "capture_stats: " + json.dumps({k: v for k, v in stats.items() if v}),
        ]
    fm += [
        "---",
        "",
        f"# {chat['name']}",
        "",
    ]
    if chat["system"].strip():
        fm += ["> **system prompt** (scrubbed):", "", "```", chat["system"].strip(), "```", ""]
    body = []
    for m in chat["messages"]:
        who = {"user": "user", "assistant": "assistant", "system": "system"}.get(m["role"], m["role"])
        body += [f"## {who}", "", m["text"].strip(), ""]
    return "\n".join(fm + body)


def export_chats(chats: list[dict], known: list[str]) -> int:
    written = 0
    for chat in chats:
        # FAIL CLOSED on the cloud path. Local-runtime chats predate this and keep the
        # historical toggle, but a cloud transcript is the one corpus that can contain
        # anything a session ever read, so "scrubbing is switched off" is not a mode it may
        # be written in — it must be a refusal, not a quieter success.
        if chat["source"] == SOURCE_CLOUD and not config.SCRUB_SECRETS:
            raise RuntimeError(
                "REFUSED to write a cloud transcript with SCRUB_SECRETS off. Cloud transcripts "
                "can contain any file a session read. Re-enable scrubbing in config.py, or "
                "capture nothing.")
        # scrub every message + the system prompt (unless scrubbing is toggled off)
        total_red = 0
        if config.SCRUB_SECRETS:
            for m in chat["messages"]:
                m["text"], r = scrub.scrub(m["text"], known, pii=config.SCRUB_PII)
                total_red += r
            chat["system"], r = scrub.scrub(chat["system"], known, pii=config.SCRUB_PII)
            total_red += r

        # Cloud transcripts land on a shelf that is NOT in RAG_SOURCE_ROOTS. Their L0 is
        # stored for audit and for B3 distillation; it is not retrievable by any seat. A
        # scrubber defect therefore cannot reach a model through recall — only through a
        # human opening the file. Local-runtime chats keep their existing home.
        day = (chat["created"][:10] or datetime.now().strftime("%Y-%m-%d"))
        base = config.RAW_CLOUD if chat["source"] == SOURCE_CLOUD else config.RAW_CHATS
        out_dir = base / day
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"{chat['source']}_{chat['id']}.md").write_text(to_markdown(chat, total_red))
        written += 1
    return written


# ---------- gather sources ------------------------------------------------------
def gather_local_runtime(state: dict, only_new: bool) -> list[dict]:
    chats: list[dict] = []
    src = config.LOCAL_RUNTIME_CONVERSATIONS
    if not src.exists():
        return chats
    seen = state["exported"].get(SOURCE_LOCAL_RUNTIME, {})
    # TODO: adjust the glob to match your local runtime's conversation filenames.
    for f in sorted(src.glob("*.conversation.json")):
        cid = f.stem.replace(".conversation", "")
        if only_new and seen.get(cid) == f.stat().st_mtime:
            continue
        chat = parse_conversation(f)
        if chat:
            chats.append(chat)
    return chats


def mark_exported(state: dict, chats: list[dict]) -> None:
    for chat in chats:
        state["exported"].setdefault(chat["source"], {})[chat["id"]] = chat["mtime"]


# ---------- commands ------------------------------------------------------------
def cmd_status(_args) -> int:
    ensure_dirs()
    raw = sum(1 for _ in config.RAW_CHATS.rglob("*.md"))
    curated = sum(1 for _ in config.CURATED.rglob("*.md"))
    src = config.LOCAL_RUNTIME_CONVERSATIONS
    lr = len(list(src.glob("*.conversation.json"))) if src.exists() else 0
    print(f"Vault: {config.DATA_DIR}")
    print(f"  Raw-Chats:        {raw} notes")
    print(f"  Curated-Examples: {curated} notes")
    print("Sources on disk:")
    if src.exists():
        print(f"  Local-runtime convos: {lr}  (source: {src})")
    else:
        # LOUD by design — the 2026-07-21 silent-capture incident was this exact case
        # going unreported. A missing source must never look like "nothing to capture."
        print(f"  Local-runtime convos: ⚠️  SOURCE MISSING — {src}")
        print(f"      → set env LEARNING_CHATS_DIR to your runtime's conversation folder;")
        print(f"        nothing will ever capture until this path exists.")
    print(f"  IDE sessions:         {'present' if config.IDE_SESSIONS.exists() else 'none'} (capture: TODO Phase 1b)")
    print(f"  IDE plugin:           {'present' if config.IDE_PLUGIN_DIR.exists() else 'none'} (capture: TODO Phase 1b)")
    print(f"Models (from model-roles.json): {config.model_map()}")
    print(f"Training readiness: notify at >= {config.CURATED_THRESHOLD_PER_MODEL} curated/model — "
          f"training is ON HOLD; revisit only with a deliberate decision.")
    return 0


def _confirm(prompt: str, auto_yes: bool) -> bool:
    if auto_yes:
        return True
    try:
        return input(f"{prompt} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def _run_export(only_new: bool, auto_yes: bool) -> int:
    ensure_dirs()
    state = load_state()
    known = scrub.known_secret_values(config.SECRET_SOURCE_FILES) if config.SCRUB_SECRETS else []
    src = config.LOCAL_RUNTIME_CONVERSATIONS
    if not src.exists():
        # Fail LOUD and non-zero. Previously this returned success with an empty capture —
        # the silent-success bug (2026-07-21). A missing source is an error, not "nothing new".
        print(f"⚠️  Capture source does not exist: {src}")
        print( "    Nothing was captured. Set env LEARNING_CHATS_DIR to your runtime's")
        print( "    conversation folder (e.g. ~/.lmstudio/conversations), then retry.")
        return 1
    chats = gather_local_runtime(state, only_new=only_new)
    if not chats:
        print("Nothing new to export." if only_new else "No chats found (source exists but empty).")
        return 0
    kind = "new/updated" if only_new else "ALL"
    scrub_note = "secrets scrubbed" if config.SCRUB_SECRETS else "RAW — scrubbing OFF"
    if not _confirm(f"Export {len(chats)} {kind} chat(s) -> {config.RAW_CHATS} ({scrub_note})?", auto_yes):
        print("Cancelled.")
        return 0
    n = export_chats(chats, known)
    mark_exported(state, chats)
    save_state(state)
    note = (f"Secret-scrub ON ({len(known)} known values + patterns)." if config.SCRUB_SECRETS
            else "Secret-scrub OFF (raw).")
    print(f"Exported {n} chat(s). {note}")
    return 0


def cmd_capture(args) -> int:
    return _run_export(only_new=True, auto_yes=args.yes)


def cmd_backfill(args) -> int:
    return _run_export(only_new=False, auto_yes=args.yes)


def cmd_capture_cloud(args) -> int:
    """Capture NEW/updated Claude Code transcripts for this project onto the Raw-Cloud shelf.

    Separate verb from `capture` on purpose. The two sources have different risk profiles and
    different destinations, so conflating them would mean one flag silently changing which
    corpus is written and how exposed it is.

    Returns 0 for "ran and found nothing" and non-zero only for a real failure, because this
    is invoked from a hook: see the hook script for why a capture must never block a session.
    """
    if not config.CLOUD_CAPTURE_ENABLED:
        print("[cloud] capture disabled (LEARNING_CLOUD_CAPTURE=0) — doing nothing.")
        return 0
    ensure_dirs()
    config.RAW_CLOUD.mkdir(parents=True, exist_ok=True)

    # THE BACKFILL GATE (00-MASTER D32(4)). --all is the backfill half, and it is the run that
    # pushes ALL history through the scrubber at once. The owner's ruling made that conditional on
    # the scrubber having a clean record on LIVE captures; scrub_audit.py is what turns that
    # sentence into a number, and this is where the number is enforced. Refusing here rather
    # than trusting the operator to remember is the whole difference between a rule and a gate
    # (the enforcement-not-prose design note). The message names the way through, because a gate that blocks without saying
    # how is one people route around.
    if getattr(args, "all", False):
        import scrub_audit
        allowed, why = scrub_audit.backfill_allowed()
        if not allowed:
            print(f"[cloud] REFUSED to backfill. {why}")
            return 2
        print(f"[cloud] backfill permitted — {why}")

    state = load_state()
    known = scrub.known_secret_values(config.SECRET_SOURCE_FILES) if config.SCRUB_SECRETS else []
    chats = gather_cloud(state, only_new=not getattr(args, "all", False))
    if not chats:
        return 0
    if not _confirm(f"Export {len(chats)} cloud transcript(s) -> {config.RAW_CLOUD}?",
                    getattr(args, "yes", False)):
        print("Cancelled.")
        return 0
    n = export_chats(chats, known)
    mark_exported(state, chats)
    save_state(state)
    totals: dict = {}
    for c in chats:
        for k, v in (c.get("capture_stats") or {}).items():
            totals[k] = totals.get(k, 0) + v
    print(f"[cloud] captured {n} transcript(s) -> {config.RAW_CLOUD}")
    print(f"[cloud] scrub ON ({len(known)} known values + patterns); "
          f"payloads {'FULL' if config.CLOUD_CAPTURE_TOOL_PAYLOADS else 'summarised'}")
    print(f"[cloud] blocks: {json.dumps({k: v for k, v in totals.items() if v})}")
    if totals.get("bad_lines") or totals.get("unknown_block") or totals.get("unknown_content"):
        print("[cloud] ⚠️  UNPARSEABLE OR UNKNOWN RECORDS SEEN. The transcript format is internal "
              "to the CLI and may have changed. Re-verify "
              "your dated platform-capability notes before trusting "
              "this capture as complete.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Learning System — capture & manage local-model chats.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    for name in ("capture", "backfill"):
        p = sub.add_parser(name)
        p.add_argument("--yes", action="store_true", help="skip the confirmation prompt (automation)")
    pc = sub.add_parser("capture-cloud", help="capture this project's Claude Code transcripts")
    pc.add_argument("--yes", action="store_true", help="skip the confirmation prompt (automation)")
    pc.add_argument("--all", action="store_true",
                    help="re-capture every transcript, not only new/updated (the BACKFILL half — "
                         "per 00-MASTER D32(4) this runs only after the scrubber has a clean "
                         "record on live sessions)")
    args = ap.parse_args()
    return {"status": cmd_status, "capture": cmd_capture, "backfill": cmd_backfill,
            "capture-cloud": cmd_capture_cloud}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
