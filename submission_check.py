"""Run only on your own evaluation deployment. Uses up to three successful model calls."""

import argparse
import asyncio
from urllib.parse import urlsplit

import aiohttp


def ensure(ok, message):
    if not ok:
        raise SystemExit(message)


async def test(url, mode):
    parts = urlsplit(url)
    ensure(
        parts.scheme == "https"
        or (parts.scheme == "http" and parts.hostname in {"localhost", "127.0.0.1"}),
        "Use HTTPS for a remote deployment.",
    )
    ensure(
        not parts.query
        and not parts.fragment
        and not parts.username
        and parts.path in ("", "/"),
        "Supply just the website origin.",
    )
    async with aiohttp.ClientSession(
        base_url=url.rstrip("/") + "/", timeout=aiohttp.ClientTimeout(total=150)
    ) as client:
        async with client.get("/api/eval/providers", allow_redirects=False) as r:
            ensure(
                r.status == 200,
                f"Providers HTTP {r.status}. Check EVAL_HOOKS=1 and URL.",
            )
            ensure(
                set((await r.json())["providers"]) == {"gemini", "groq"},
                "Unexpected providers",
            )
        async with client.post(
            "/api/eval/team",
            json={"rpm": 10, "budget_inr": 1, "blocked_topics": ["test-deny"]},
            allow_redirects=False,
        ) as r:
            ensure(r.status == 200, f"Create team HTTP {r.status}")
            key = (await r.json())["api_key"]
        print("PASS both evaluation hooks")
        for model, disabled in [("auto", None), ("gemini", "gemini"), ("groq", "groq")]:
            headers = {"Authorization": "Bearer " + key, "Cache-Control": "no-cache"}
            if disabled:
                headers["X-Tomato-Chaos"] = "fail-provider=" + disabled
            async with client.post(
                "/v1/chat/completions",
                headers=headers,
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": "Reply with OK."}],
                },
                allow_redirects=False,
            ) as r:
                ensure(r.status == 200, f"{model} request failed, HTTP {r.status}")
                ensure(
                    r.headers["X-Tomato-Mode"] == mode,
                    "Unexpected simulation/live mode",
                )
                provider = r.headers["X-Tomato-Provider"]
                ensure(
                    provider in ("gemini", "groq") and provider != disabled,
                    "Wrong provider",
                )
                if disabled:
                    ensure(r.headers["X-Tomato-Fallback"] == "true", "Missing fallback")
                ensure((await r.json())["usage"]["total_tokens"] > 0, "No token usage")
                print("PASS", mode, model, "answered by", provider)
        async with client.post(
            "/v1/chat/completions",
            headers={"Authorization": "Bearer " + key},
            json={
                "model": "auto",
                "messages": [{"role": "user", "content": "test-deny"}],
            },
            allow_redirects=False,
        ) as r:
            ensure(r.status == 403, "Blocked topic test failed")
        print(
            "PASS blocked topic. One test team was created. Revoke it in Teams & keys when finished."
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("url", nargs="?", default="http://127.0.0.1:8080")
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args()
    asyncio.run(test(args.url, "demo" if args.demo else "live"))
