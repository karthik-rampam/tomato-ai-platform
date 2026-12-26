import asyncio
import json
import os
import sys
import tempfile
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

import core


async def check():
    with tempfile.TemporaryDirectory() as folder:
        os.environ["DB"] = folder + "/test.db"
        core.setup()
        d = core.connection()
        for team, amount, days in [(1, 3, 1), (2, 2, 1), (2, 2, 1), (1, 100, 0)]:
            d.execute(
                "insert into traces(data) values(?)",
                (
                    json.dumps(
                        dict(team=team, inr=amount, ts=time.time() - days * 86400)
                    ),
                ),
            )
        d.close()
        async with stdio_client(
            StdioServerParameters(
                command=sys.executable,
                args=["spend_mcp.py"],
                env={"DB": os.environ["DB"]},
            )
        ) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                result = await session.call_tool("top_spender_yesterday", {})
                assert (
                    result.structuredContent["team"] == 2
                    and result.structuredContent["inr"] == 4
                ), result
                print("MCP aggregation passed")


asyncio.run(check())
