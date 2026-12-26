"""Small opt-in live test. Never infer provider success from a fallback."""

import argparse
import asyncio
import getpass
import json
import os

import aiohttp

from agent import refund
from core import base, models


def check(condition, reason):
    if not condition:
        raise RuntimeError(reason)


async def probe(client, provider, stream):
    payload = dict(
        model=provider,
        stream=stream,
        messages=[dict(role="user", content="Reply with just the word OK.")],
    )
    async with client.post("/v1/chat/completions", json=payload) as response:
        if response.status != 200:
            raise RuntimeError(
                f"HTTP {response.status}. Check the server terminal and dashboard for quota, key or model errors."
            )
        check(
            response.headers.get("X-Tomato-Mode") == "live",
            "Simulation detected. Start start_live.py first.",
        )
        actual = response.headers.get("X-Tomato-Provider")
        check(
            actual == provider, f"Fallback to {actual}. Requested provider unverified."
        )
        if stream:
            raw = await response.text()
            check(raw.strip().endswith("data: [DONE]"), "Incomplete stream")
            chunks = [
                json.loads(line[5:])
                for line in raw.splitlines()
                if line.startswith("data:") and line[5:].strip() != "[DONE]"
            ]
            text = "".join(
                c["delta"].get("content") or ""
                for chunk in chunks
                for c in chunk.get("choices", [])
            )
            usage = next(
                (
                    u
                    for x in reversed(chunks)
                    if (u := x.get("usage") or (x.get("x_groq") or {}).get("usage"))
                ),
                {},
            )
        else:
            data = await response.json()
            text = data["choices"][0]["message"]["content"]
            usage = data["usage"]
        check(
            bool(text and text.strip()) and usage.get("total_tokens", 0) > 0,
            "Missing text or token usage.",
        )
        print(
            "PASS",
            provider,
            "stream" if stream else "chat",
            usage["total_tokens"],
            "tokens",
            response.headers["X-Request-ID"],
        )


async def run(args):
    key = (
        os.environ.get("TEAM_KEY")
        or getpass.getpass("Paste the Tomato team key (tm_...): ").strip()
    )
    check(key.startswith("tm_"), "Use the team key from Teams & keys.")
    failures = []
    async with aiohttp.ClientSession(
        base_url=base,
        headers={"Authorization": "Bearer " + key, "Cache-Control": "no-cache"},
    ) as client:
        for provider in [args.provider] if args.provider else models:
            for stream in (False, True):
                try:
                    await probe(client, provider, stream)
                except (
                    RuntimeError,
                    aiohttp.ClientError,
                    TimeoutError,
                    ValueError,
                    KeyError,
                    IndexError,
                ) as ex:
                    print("FAIL", provider, str(ex))
                    failures.append(provider)
                    break
    check(
        not failures, "Some checks failed. Resolve the errors before testing the agent."
    )
    if args.agent:
        result = await refund(key, 101)
        check(result["state"] == "refunded", "Unexpected mock order state")
        print("PASS mock refund", result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--provider",
        choices=list(models),
        help="Test only this provider's chat and stream",
    )
    parser.add_argument(
        "--agent",
        action="store_true",
        help="Also run the refund workflow via team routing",
    )
    try:
        asyncio.run(run(parser.parse_args()))
    except (RuntimeError, aiohttp.ClientError, TimeoutError) as ex:
        raise SystemExit(str(ex))
