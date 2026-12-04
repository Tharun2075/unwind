"""Ask `relate serve --mcp stdio` for the taint count, the way an AI agent would.

    pip install -e '.[mcp]'          # the official MCP Python SDK (MIT), Python 3.10+
    python scripts/mcp_taint.py      # uses ./.bin/relate or `relate` on PATH (make relate-check fetches it)
"""
import asyncio
import json
import os
import shutil
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

STORE = sys.argv[1] if len(sys.argv) > 1 else "unwind.rl"
RELATE = os.environ.get("RELATE_BIN") or shutil.which("relate") or "./.bin/relate"
QUERY = (
    "MATCH (:Agent {name: $agent})-[:WROTE]->(bad:Write)<-[:DERIVED_FROM*0..8]-(w:Write) "
    "WHERE bad.seq >= $since RETURN count(DISTINCT w) AS tainted"
)


async def main():
    stats = json.load(open("results/stats.json"))
    params = {"agent": stats["bad_agent"], "since": stats["since_seq"]}
    server = StdioServerParameters(
        command=RELATE,
        args=["serve", "-d", STORE, "--read-only", "--mcp", "stdio"],
        env={**os.environ, "DO_NOT_TRACK": "1"},
    )
    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            print("tools:", ", ".join(t.name for t in tools.tools))
            print("call: read_cypher", json.dumps({"statement": QUERY, "parameters": params}))
            result = await session.call_tool("read_cypher", {"statement": QUERY, "parameters": params})
            body = json.loads(result.content[0].text)
            print("rows:", json.dumps(body["rows"]), "error:", body["error"])


asyncio.run(main())
