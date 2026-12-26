"""Exercise both live HTTP paths against loopback fixtures. No remote requests."""

import asyncio
import os
import queue
import tempfile
from unittest.mock import patch

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer

import core
import gateway
import simulator
from agent import refund
from control import config
from live_check import probe


async def test():
    seen = []

    async def fixture(r):
        p = r.match_info["provider"]
        b = await r.json()
        assert b["model"] == core.models[p]
        assert r.headers["Authorization"] == "Bearer fake-" + p
        seen.append(p)
        return await simulator.mock(r)

    app = web.Application()
    app.router.add_post("/{provider}/chat/completions", fixture)
    with (
        tempfile.TemporaryDirectory() as folder,
        patch.dict(
            os.environ,
            {
                "DB": folder + "/db",
                "GEMINI_API_KEY": "fake-gemini",
                "GROQ_API_KEY": "fake-groq",
            },
        ),
    ):
        core.setup()
        db = core.connection()
        team = db.execute(
            "insert into teams(config) values(?)", (config({}),)
        ).lastrowid
        key = core.issue(db, team)
        db.close()
        async with TestServer(app) as upstream:
            urls = {p: str(upstream.make_url("/" + p)) for p in core.models}
            async with aiohttp.ClientSession() as outbound:
                gateway.client = outbound
                gateway.db = core.connection()
                gateway.events = queue.Queue()
                gateway.demo = False
                gateway.urls = urls
                front = web.Application()
                front.router.add_post("/v1/chat/completions", gateway.chat)
                async with TestServer(front) as server:
                    async with aiohttp.ClientSession(
                        base_url=str(server.make_url("/")),
                        headers={
                            "Authorization": "Bearer " + key,
                            "Cache-Control": "no-cache",
                        },
                    ) as client:
                        for provider in core.models:
                            for stream in (False, True):
                                await probe(client, provider, stream)
                        assert seen == ["gemini", "gemini", "groq", "groq"]
                        with patch("agent.base", str(server.make_url("/")).rstrip("/")):
                            assert (await refund(key, 101))["state"] == "refunded"
                        gateway.breakers["gemini"] = [3, float("inf")]
                        try:
                            await probe(client, "gemini", False)
                        except RuntimeError as e:
                            assert "Fallback" in str(e)
                        else:
                            raise AssertionError("Fallback counted as verification")
                gateway.db.close()
    print("Offline adapter tests passed, including fallback rejection")


if __name__ == "__main__":
    asyncio.run(test())
