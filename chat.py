"""Ask one question through Tomato. No direct provider access."""

import argparse
import asyncio
import getpass
import os

import aiohttp

from core import base


async def ask(provider, question):
    key = os.getenv("TEAM_KEY") or getpass.getpass("Tomato team key (tm_...): ").strip()
    if not key.startswith("tm_"):
        raise SystemExit("Use the team API key issued in Teams & keys.")
    async with aiohttp.ClientSession() as client:
        async with client.post(
            base + "/v1/chat/completions",
            headers={"Authorization": "Bearer " + key},
            json={
                "model": provider,
                "messages": [{"role": "user", "content": question}],
            },
        ) as r:
            data = await r.json()
            if r.status != 200:
                raise SystemExit(f"HTTP {r.status}: {data['error']['message']}")
            print(
                "Mode:",
                r.headers["X-Tomato-Mode"],
                "| Provider:",
                r.headers["X-Tomato-Provider"],
                "| Cache:",
                r.headers["X-Tomato-Cache"],
                "| Tokens:",
                data["usage"]["total_tokens"],
            )
            print(data["choices"][0]["message"]["content"])


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("provider", choices=["auto", "gemini", "groq"])
    p.add_argument("question")
    args = p.parse_args()
    try:
        asyncio.run(ask(args.provider, args.question))
    except aiohttp.ClientError as e:
        raise SystemExit(f"Check the local server: {e}")
