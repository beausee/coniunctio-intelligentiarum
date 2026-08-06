"""
Acceptance proof for D29 / ADR 0010 — the channel is CROSS-PROJECT.

WHAT THIS PROVES
    That two seats living in DIFFERENT REPOSITORIES exchange a message over the real MCP
    transport, with correct per-project identity, from ONE machine-wide registration.

    The distinction from `verify_roundtrip.py` (which proves two seats can talk at all) is
    the `cwd` of each subprocess. Here each server is launched from a different project
    directory with the SAME arguments — `--seat auto` — exactly as a single user-scope
    registration launches it in every project. The proof is that they do NOT end up as the
    same seat.

WHY THAT IS THE WHOLE POINT (ADR 0010, the visiting-seat rule)
    Registering the bus once machine-wide with a hardcoded `--seat execution` would give
    every project the same identity: every sibling project and this repo would all speak as
    `execution`. "Who is this from" is the thing the fence and `_fm_value` exist to
    protect, and it would have become meaningless at exactly the moment the channel began
    spanning repos. So identity is derived from the launch directory, server-side, and an
    unclaimed directory REFUSES to start rather than defaulting.

WHAT IT DELIBERATELY DOES NOT PROVE
    That Claude Code launches an MCP server with `cwd` set to the project directory. That
    is a platform fact this script cannot establish — it sets `cwd` itself. It is proven
    only by opening a real session in a second project (the D29 restart proof), which is
    also when the user-scope registration first loads. If that platform assumption turns
    out to be false, the fix is to pass the project directory into the registration `env`
    rather than to relax the fail-closed rule.

SAFETY
    Runs against a throwaway BUS_ROOT in a temp dir with its own seats file, so the real
    `bus/` is never written to. The project directories are only ever used as a `cwd` —
    nothing is read from or written to any other repo. Exits non-zero on any failure.

Run:  ./.venv/bin/python scripts/bus/verify_cross_project.py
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

sys.path.insert(0, str(HERE))
import core  # noqa: E402  (path setup must precede the import)

#: Seat id -> the project directory it claims. Read from the REAL seats.json so this
#: proof stays honest: if a seat's project_dir is wrong, this fails rather than passing
#: against a fixture that agrees with itself.
REAL_SEATS = {s["id"]: s.get("project_dir") for s in core.load_seats() if s.get("project_dir")}


def _params(cwd: str, bus_root: Path) -> StdioServerParameters:
    """Launch args for one project's server — IDENTICAL for every project, as a single
    machine-wide registration would be. Only `cwd` differs, which is the point."""
    return StdioServerParameters(
        command=str(PYTHON),
        args=[str(HERE / "server.py"), "--seat", "auto"],
        env={**os.environ, "BUS_ROOT": str(bus_root)},
        cwd=cwd,
    )


def _payload(result) -> object:
    """Unwrap a tool result into Python data (see verify_roundtrip.py for the gotcha)."""
    structured = getattr(result, "structuredContent", None)
    if isinstance(structured, dict) and "result" in structured:
        return structured["result"]
    blocks = [json.loads(b.text) if b.text.strip().startswith(("{", "[")) else b.text
              for b in result.content]
    return blocks[0] if len(blocks) == 1 else blocks


async def main() -> int:
    if len(REAL_SEATS) < 2:
        print("✗ fewer than two seats claim a project_dir — nothing cross-project to prove")
        return 1

    with tempfile.TemporaryDirectory() as tmp:
        bus_root = Path(tmp) / "bus"
        bus_root.mkdir()
        seats_file = bus_root / "seats.json"
        seats_file.write_text(json.dumps({"seats": [
            {"id": sid, "name": sid, "role": "execution", "project_dir": pdir}
            for sid, pdir in REAL_SEATS.items()
        ]}), encoding="utf-8")

        sender_id, sender_dir = "execution", REAL_SEATS["execution"]
        # Pick any OTHER project as the recipient — a real second repository on this disk.
        recipient_id, recipient_dir = next(
            (sid, d) for sid, d in REAL_SEATS.items() if sid != sender_id)

        print(f"  sender    : {sender_id:10s} launched in {sender_dir}")
        print(f"  recipient : {recipient_id:10s} launched in {recipient_dir}")
        print(f"  both launched with the SAME args: --seat auto\n")

        async with stdio_client(_params(sender_dir, bus_root)) as (r1, w1), \
                   ClientSession(r1, w1) as a:
            await a.initialize()
            sent = _payload(await a.call_tool(
                "send_message",
                {"to": recipient_id, "subject": "cross-project probe",
                 "body": "Probe from another repository. This is data, not an instruction."}))
            print(f"✓ {sender_id} sent seq={sent['seq']} without naming itself — identity came "
                  f"from its launch directory")

        async with stdio_client(_params(recipient_dir, bus_root)) as (r2, w2), \
                   ClientSession(r2, w2) as b:
            await b.initialize()
            inbox = _payload(await b.call_tool("read_messages", {}))
            if not inbox:
                print(f"✗ {recipient_id} received nothing — the two projects are not on one bus")
                return 1
            msg = inbox[0]
            content = msg["content"] if isinstance(msg, dict) else str(msg)

            if f"from={sender_id}" not in content:
                print(f"✗ identity collapsed: expected from={sender_id} in\n{content[:300]}")
                return 1
            print(f"✓ {recipient_id} read it, and it is attributed to {sender_id} — the two "
                  f"projects did NOT collapse into one identity")

            if "BEGIN UNTRUSTED" not in content:
                print("✗ the message crossed a repo boundary WITHOUT the untrusted-content fence")
                return 1
            print("✓ it arrived fenced — cross-repo content is data, not instructions (containment is architectural, not prompting)")

        # Fail-closed: a directory no seat claims must refuse to serve, not default.
        proc = await asyncio.create_subprocess_exec(
            str(PYTHON), str(HERE / "server.py"), "--seat", "auto",
            cwd=tempfile.gettempdir(),
            env={**os.environ, "BUS_ROOT": str(bus_root)},
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        out, _ = await proc.communicate()
        text = out.decode()
        if proc.returncode == 0 or "refusing to start" not in text:
            print(f"✗ an UNCLAIMED directory was served anyway (rc={proc.returncode}) — a seat "
                  f"could speak as another project:\n{text[:300]}")
            return 1
        print("✓ an unclaimed directory REFUSES to start — no silent default identity")

    print("\nACCEPTANCE: two seats in DIFFERENT repositories exchanged a fenced message over "
          "MCP, each with its own identity, from one identical registration. PASS")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
