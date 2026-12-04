#!/usr/bin/env python3
"""unwind — a Relate extension (MCP stdio client).

Scaffolded by `relate extension init unwind`. The package is
`extension.json` (the manifest the host parses — mount name, MCP revision,
flag table, commit policy) plus this executable (the file the host spawns);
`README.md` is the quickstart and is not part of the install.

Glue: the transport contract lives in docs/api/extensions/spec.md, "The Transport contract". The transport and
the minimal client below are generated inline — no published client
dependency to install or manage: re-scaffold with `relate extension init`
or copy that section when the contract changes.

Edit `walk()`; everything above it is the generated glue. Standard library
only: python3 is the whole runtime.
"""

from __future__ import annotations

import json
import sys
from typing import Any

# The MCP revision this package speaks — the manifest's `protocol` and the
# handshake's `protocolVersion`. A host that answers another revision fails
# the handshake instead of downgrading.
PROTOCOL_VERSION = "2025-06-18"
NAME = "unwind"
VERSION = "0.1.0"


def read_envelope() -> dict[str, Any]:
    """The host's request envelope: the manifest's resolved flag values, one
    JSON line on stdin, written before the session starts."""
    line = sys.stdin.readline()
    if not line:
        raise SystemExit("mcp: the host wrote no request envelope")
    return json.loads(line)


class Client:
    """The minimal MCP client: one JSON-RPC line per message, ids echoed.

    The host is the MCP server — it alone owns the store — so every call
    below is a `tools/call` on its five-tool table. The handshake publishes
    the mount's caps and the store's capacity; both stay on the client after
    `start()` so a walk can size its work against them.
    """

    def __init__(self) -> None:
        self._next_id = 0
        self.caps: dict[str, Any] = {}
        self.capacity: dict[str, Any] = {}

    def _send(self, message: dict[str, Any]) -> None:
        sys.stdout.write(json.dumps(message, separators=(",", ":")) + "\n")
        sys.stdout.flush()

    def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self._next_id += 1
        request_id = self._next_id
        self._send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        while True:
            line = sys.stdin.readline()
            if not line:
                raise SystemExit(f"mcp: the host closed the session before answering {method}")
            message = json.loads(line)
            if message.get("id") != request_id:
                continue  # a notification, or an answer nobody asked for
            if "error" in message:
                raise SystemExit(f"mcp: {method} refused: {json.dumps(message['error'])}")
            return message.get("result", {})

    def start(self) -> dict[str, Any]:
        """Read the envelope, run the initialize handshake, confirm it."""
        envelope = read_envelope()
        result = self.request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": NAME, "version": VERSION},
            },
        )
        answered = result.get("protocolVersion")
        if answered != PROTOCOL_VERSION:
            raise SystemExit(f"mcp: the host speaks {answered!r}, not {PROTOCOL_VERSION!r}")
        self.caps = result.get("caps", {})
        self.capacity = result.get("capacity", {})
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return envelope

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """One `tools/call`; returns the tool's JSON result."""
        result = self.request("tools/call", {"name": tool, "arguments": arguments})
        for block in result.get("content", []):
            if block.get("type") == "text":
                return json.loads(block["text"])
        raise SystemExit(f"mcp: '{tool}' answered no text content")


# Read only: this extension never writes the store. It answers "how far did one
# agent's bad writes spread, and what did Unwind decide?" inside `relate run`.
TAINT = """MATCH p = (:Agent {{name: $agent}})-[:WROTE]->(bad:Write)<-[:DERIVED_FROM*0..{max_hops}]-(w:Write)
WHERE bad.seq >= $since
WITH w, min(length(p)) - 1 AS hops
RETURN hops, count(*) AS writes ORDER BY hops"""

VERDICTS = "MATCH ()-[v:VERDICT]->() RETURN v.kind AS kind, count(*) AS n ORDER BY kind"


def walk(client: Client, envelope: dict[str, Any]) -> None:
    """Count the taint tree by hop and the verdicts already in the store."""
    agent = envelope["agent"]
    since = int(envelope["since"])
    max_hops = int(envelope["max_hops"])
    if not 0 <= max_hops <= 32:
        raise SystemExit("unwind: --max_hops must be between 0 and 32")
    taint = client.call(
        "read_cypher",
        {"statement": TAINT.format(max_hops=max_hops), "parameters": {"agent": agent, "since": since}},
    )
    verdicts = client.call("read_cypher", {"statement": VERDICTS})
    by_hop = {r["hops"]: r["writes"] for r in taint.get("rows", [])}
    total = sum(by_hop.values())
    hops = " / ".join(f"{h}:{n}" for h, n in sorted(by_hop.items()))
    kinds = " / ".join(f"{r['kind']} {r['n']}" for r in verdicts.get("rows", []))
    client.call(
        "report_output",
        {
            "text": f"{NAME}: {agent} since seq {since}: {total} tainted writes (by hop {hops}); verdicts {kinds or 'none yet'}",
            "starters": [
                "MATCH (:Incident)-[v:VERDICT {kind: 'REVIEW'}]->(w:Write) RETURN w.id, w.field, v.reason",
            ],
        },
    )


def main() -> None:
    client = Client()
    walk(client, client.start())


if __name__ == "__main__":
    main()
