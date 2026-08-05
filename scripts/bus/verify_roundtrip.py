"""
End-to-end acceptance proof for the orchestration bus (Phase 2, v1 success gate).

WHAT THIS PROVES
    That two locally-reachable seats exchange a message THROUGH THE MCP SERVER — not
    through the Python core directly. It launches two real `server.py` subprocesses
    over stdio (one per seat, exactly as Claude Code would), drives them with the
    official MCP client, and walks a full turn-control cycle:

        execution --(over)--> ollama   ollama acks, replies --(over)--> execution

    It then re-reads the message files off disk to confirm the substrate stayed
    human-readable markdown (Decision D3).

WHY A SEPARATE SCRIPT RATHER THAN A UNIT TEST
    `test_core.py` covers the logic and must stay fast and dependency-light. This is
    the *gate evidence* — it needs the real MCP transport and two subprocesses, which
    is too slow and too environment-dependent for the unit suite. Run it when you need
    to demonstrate the acceptance criterion, not on every edit.

SAFETY
    Runs against a throwaway BUS_ROOT in a temp dir, so the project's real `bus/` is
    never written to. Exits non-zero on any failed assertion.

Run:  ./.venv/bin/python scripts/bus/verify_roundtrip.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
PYTHON = REPO / ".venv" / "bin" / "python"

SEATS = {
    "seats": [
        {"id": "execution", "name": "EXECUTION — Claude Code", "role": "execution"},
        {"id": "ollama", "name": "Local cook — Ollama", "role": "reviewer"},
    ]
}


def _params(seat: str, bus_root: Path) -> StdioServerParameters:
    """Launch args for one seat's server process. BUS_ROOT is passed through the
    environment so both subprocesses share the same throwaway bus."""
    return StdioServerParameters(
        command=str(PYTHON),
        args=[str(HERE / "server.py"), "--seat", seat],
        env={**os.environ, "BUS_ROOT": str(bus_root)},
    )


def _payload(result) -> object:
    """Unwrap a tool result into Python data.

    GOTCHA: FastMCP emits ONE content block PER ITEM when a tool returns a list, so
    reading `content[0]` alone silently gives you just the first element (this bit us
    on the first run — `list_seats` came back as a bare dict). Prefer the structured
    payload when the SDK provides it, and fall back to parsing every block.

    Kept in one place because this is exactly the shape that changes between SDK
    majors — SDK v2 (stable targeted 2026-07-27) is the next break to watch.
    """
    structured = getattr(result, "structuredContent", None)
    if structured:
        # FastMCP wraps non-dict returns (e.g. a list) under a "result" key.
        return structured.get("result", structured) if isinstance(structured, dict) else structured

    blocks = []
    for block in result.content:
        text = getattr(block, "text", None)
        if text is None:
            continue
        try:
            blocks.append(json.loads(text))
        except json.JSONDecodeError:
            blocks.append(text)
    return blocks[0] if len(blocks) == 1 else blocks


async def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        bus_root = Path(tmp) / "bus"
        bus_root.mkdir()
        (bus_root / "seats.json").write_text(json.dumps(SEATS, indent=2), encoding="utf-8")

        async with stdio_client(_params("execution", bus_root)) as (er, ew), \
                   stdio_client(_params("ollama", bus_root)) as (orr, ow):
            async with ClientSession(er, ew) as execution, ClientSession(orr, ow) as ollama:
                await execution.initialize()
                await ollama.initialize()
                print("✓ both seats connected over MCP stdio")

                tools = sorted(t.name for t in (await execution.list_tools()).tools)
                assert tools == ["ack_messages", "check_messages", "list_seats",
                                 "read_messages", "send_message"], tools
                print(f"✓ tools exposed: {', '.join(tools)}")

                seats = _payload(await execution.call_tool("list_seats", {}))
                assert {s["id"] for s in seats} == {"execution", "ollama"}
                print(f"✓ list_seats → {[s['id'] for s in seats]}")

                sent = _payload(await execution.call_tool("send_message", {
                    "to": "ollama",
                    "subject": "Phase 2 acceptance probe",
                    "body": "Round-trip test. Please ack and reply.",
                    "status": "over",
                }))
                print(f"✓ execution sent seq={sent['seq']} status={sent['status']}")

                state = _payload(await ollama.call_tool("check_messages", {}))
                assert state["actionable"] == 1 and state["holds_turn"] is True, state
                print(f"✓ ollama polled: actionable={state['actionable']} holds_turn={state['holds_turn']}")

                inbox = _payload(await ollama.call_tool("read_messages", {}))
                assert len(inbox) == 1, inbox
                assert "BEGIN UNTRUSTED" in inbox[0]["content"]  # nonce-marked since 2026-07-26
                print("✓ ollama read it; untrusted-content banner present")

                # Turn control, THE DOWNGRADE RULE: passing the turn before acking is
                # refused — but the message itself must still be delivered, not eaten.
                early = _payload(await ollama.call_tool("send_message", {
                    "to": "execution", "subject": "premature",
                    "body": "DO NOT LOSE THIS", "status": "over",
                }))
                assert early["status"] == "working", early
                assert "downgraded" in (early.get("turn_note") or ""), early
                kept = _payload(await execution.call_tool("read_messages", {}))
                assert any("DO NOT LOSE THIS" in m["content"] for m in kept), kept
                state = _payload(await execution.call_tool("check_messages", {}))
                assert state["holds_turn"] is False, state
                print("✓ turn control held: turn NOT passed, but the message survived")

                acked = _payload(await ollama.call_tool("ack_messages", {"ids": [inbox[0]["id"]]}))
                assert acked["acked"] == [inbox[0]["id"]], acked
                print(f"✓ ollama acked {acked['acked'][0][:38]}…")

                reply = _payload(await ollama.call_tool("send_message", {
                    "to": "execution", "subject": "Ack — probe received",
                    "body": "Received and handled. Turn returned.", "status": "over",
                }))
                print(f"✓ ollama replied seq={reply['seq']} (turn passed back)")

                # Inbox now holds the downgraded message AND the real reply.
                back = _payload(await execution.call_tool("read_messages", {}))
                assert [m["status"] for m in back] == ["working", "over"], back
                print(f"✓ execution received the reply: {back[-1]['subject']!r}")
                state = _payload(await execution.call_tool("check_messages", {}))
                assert state["holds_turn"] is True, state
                print("✓ turn correctly returned only by the 'over' message")

        # Substrate check (D3): the messages must still be readable markdown on disk.
        files = sorted((bus_root / "seats").rglob("*.md"))
        assert len(files) == 3, [str(f) for f in files]
        sample = files[0].read_text(encoding="utf-8")
        assert sample.startswith("---") and "status:" in sample
        print(f"✓ substrate intact: {len(files)} markdown files, frontmatter readable by eye")

    print("\nACCEPTANCE: two seats exchanged a message over MCP with no human relay. PASS")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
