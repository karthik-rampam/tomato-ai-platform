import asyncio
import json
import os
import sys
import tempfile
import time

import aiohttp

from agent import refund
from core import base
from test_server import test_server

guided = "--guided" in sys.argv


def step(title):
    if guided:
        print("\n" + title, flush=True)
        input("Press Enter to continue... ")


async def test():
    burst = False
    async with aiohttp.ClientSession(base_url=base) as client:

        async def post(url, data, key="local", status=200, **extra):
            async with client.post(
                url, json=data, headers={"Authorization": "Bearer " + key, **extra}
            ) as r:
                raw = await r.text()
                if guided and not burst:
                    h = r.headers
                    print(
                        f"{r.status} {url} {str(data.get('messages', [{}])[-1].get('content', ''))[:100]} | provider={h.get('X-Tomato-Provider', '-')} cache={h.get('X-Tomato-Cache', '-')}"
                    )
                    if data.get("stream"):
                        print(raw[:1300])
                    elif "choices" in raw:
                        print(
                            "Answer:",
                            json.loads(raw)["choices"][0]["message"]["content"],
                        )
                    elif r.status >= 400:
                        print(raw)
                assert r.status == status, (url, raw[:200], r.status, status)
                if data.get("stream") and status == 200:
                    assert raw.endswith("data: [DONE]\n\n") and "total_tokens" in raw
                    return raw, r.headers
                return json.loads(raw), r.headers

        async def info():
            async with client.get(
                "/admin", headers={"Authorization": "Bearer local"}
            ) as r:
                return await r.json()

        async def traced(ids):
            for _ in range(100):
                rows = [t for t in (await info())["traces"] if t["id"] in ids]
                if len(rows) == len(ids):
                    return rows
                await asyncio.sleep(0.05)
            raise AssertionError("Timed out waiting for trace writer")

        async def team(**opts):
            return (await post("/api/eval/team", opts))[0]["api_key"]

        for i in range(300):
            try:
                async with client.get("/api/eval/providers") as res:
                    if res.status == 200:
                        assert (await res.json())["providers"] == ["gemini", "groq"]
                        break
            except aiohttp.ClientError:
                pass
            await asyncio.sleep(0.1)
        else:
            raise RuntimeError("startup")
        step(
            "1. Open http://127.0.0.1:8080 and connect with admin key local. Test bad key, blocked topic, zero budgets and one request per minute. Expected errors are 401, 403 and 429."
        )
        key = await team(rpm=500, blocked_topics=["gambling"])

        async def chat(s, k=key, status=200, headers={}, **opts):
            return await post(
                "/v1/chat/completions",
                dict(model="auto", messages=[dict(role="user", content=s)], **opts),
                k,
                status,
                **headers,
            )

        await chat("x", "bad", 401)
        await chat("Gambling advice", status=403)
        await chat("x", await team(budget_inr=0), 429)
        await chat("x", await team(token_budget=1), 429)
        limited = await team(rpm=1)
        await chat("yes", limited)
        await chat("yes", limited, 429)
        step(
            "2. Redact phone, email, PAN and Aadhaar, including Hindi digits. Look for bracketed labels."
        )
        a, _ = await chat(
            "मेरा नंबर ९८७६५४३२१०  a@example.com ABCDE1234F 1234 2345 6789 +91 9876543210"
        )
        assert all(
            "[" + s + "]" in str(a) for s in ["EMAIL", "PAN", "PHONE", "AADHAAR"]
        ), a
        step(
            "3. Cache. Expect MISS, HIT, MISS for another team and MISS for negation. Then force Gemini failure and expect Groq."
        )
        assert (await chat("Delivery fee?"))[1]["X-Tomato-Cache"] == "MISS"
        assert (await chat("Shipping price?"))[1]["X-Tomato-Cache"] == "HIT"
        assert (await chat("Shipping price?", await team()))[1][
            "X-Tomato-Cache"
        ] == "MISS"
        assert (await chat("No delivery fee?"))[1]["X-Tomato-Cache"] == "MISS"
        assert (
            await chat(
                "Delivery fee?", headers={"X-Tomato-Chaos": "fail-provider=gemini"}
            )
        )[1]["X-Tomato-Provider"] == "groq"
        step(
            '4. Repair invalid JSON. Check for {"ok":true} and two attempts in Recent traces.'
        )
        schema = dict(
            type="json_schema",
            json_schema=dict(name="check", schema=dict(type="object", required=["ok"])),
        )
        a, h = await chat("invalid", response_format=schema)
        assert (
            float(h["X-Tomato-Cost-INR"]) == 0.000728
            and json.loads(a["choices"][0]["message"]["content"])["ok"]
        )
        step(
            "5. Stream tool calls with one provider disabled each time. Look for tool_calls and [DONE]."
        )
        for provider in ("groq", "gemini"):
            data, h = await chat(
                "refund",
                stream=True,
                tools=[dict(type="function", function=dict(name="lookup"))],
                headers={"X-Tomato-Chaos": "fail-provider=" + provider},
            )
            assert "tool_calls" in data and h["X-Tomato-Provider"] != provider
        step(
            "6. Refund orders 101, 102, 101. Check refunded, expired, refunded and match trace IDs in Overview."
        )
        for num, state in [(101, "refunded"), (102, "expired"), (101, "refunded")]:
            result = await refund(key, num)
            print(result)
            assert result["state"] == state
            await traced(result["traces"])
        step(
            "7. Save two prompts, promote v2 and evaluate both models. Inspect Prompts & evaluations after this step."
        )
        for body in ["Label {{case}}", "Classify {{case}}"]:
            await post("/admin/prompt", dict(team=1, name="support", body=body))
        await post("/admin/promote", dict(team=1, name="support", version=2))
        await post(
            "/admin/run",
            dict(
                team=1,
                name="support",
                versions=[1, 2],
                dataset=[
                    dict(variables=dict(case="damaged"), expected="approve"),
                    dict(variables=dict(case="late"), expected="deny"),
                ],
            ),
        )
        for _ in range(50):
            job = (await info())["jobs"][0]
            if job["status"] == "done":
                break
            await asyncio.sleep(0.1)
        assert [r["accuracy"] for r in json.loads(job["result"])] == [0, 0, 1, 1], job
        step(
            "8. Check v1 and v2 scores. Then test simulated 429, 500, open circuit, recovery and timeout."
        )
        for s in ("429", "500", "probe"):
            assert (await chat(s))[1]["X-Tomato-Provider"] == "groq"
        await asyncio.sleep(2.1)
        assert (await chat("healthy"))[1]["X-Tomato-Provider"] == "gemini"
        _, slow = await chat("slow")
        assert slow["X-Tomato-Provider"] == "groq"
        await traced([slow["X-Request-ID"]])
        report = await info()
        assert report["teams"][0]["tokens"] == sum(
            x["tokens"] for x in report["traces"] if x["team"] == 1
        )
        step(
            "9. Test 20 simultaneous requests on a small budget and confirm cache similarity and expiry."
        )
        tiny = await team(token_budget=720)

        async def race():
            async with client.post(
                "/v1/chat/completions",
                headers={"Authorization": "Bearer " + tiny},
                json=dict(stream=True, messages=[dict(role="user", content="test")]),
            ) as res:
                await res.read()
                return res.status

        codes = await asyncio.gather(*(race() for _ in range(20)))
        assert 429 in codes and 200 in codes and set(codes) == {429, 200}
        exp = await team(ttl=1, threshold=1)
        await chat("Delivery fee?", exp)
        assert (await chat("Shipping price?", exp))[1]["X-Tomato-Cache"] == "MISS"
        assert (await chat("Delivery fee?", exp))[1]["X-Tomato-Cache"] == "HIT"
        await asyncio.sleep(1.1)
        assert (await chat("Delivery fee?", exp))[1]["X-Tomato-Cache"] == "MISS"
        await post(
            "/admin/update", dict(team=1, policy="ab", routes={"refund": "quality"})
        )
        step("10. Run five A/B requests. Check assigned provider counts in Overview.")
        for i in range(5):
            _, ab = await chat("AB " + str(i))
        await traced([ab["X-Request-ID"]])
        assert sum(a["requests"] for a in (await info())["arms"].values()) == 5
        await post("/admin/update", dict(team=1, policy="cheapest"))
        assert (await chat("What is photosynthesis?"))[1]["X-Tomato-Cache"] == "MISS"
        assert (await chat("Explain photosynthesis."))[1]["X-Tomato-Cache"] == "HIT"
        assert (await chat("Explain respiration."))[1]["X-Tomato-Cache"] == "MISS"
        assert (await chat("Explain photosynthesis.", await team()))[1][
            "X-Tomato-Cache"
        ] == "MISS"
        assert not (await info())["comparisons"]
        await post("/admin/update", dict(team=1, shadow_pct=100))
        _, h = await chat("Explain optical fibers.")
        for _ in range(40):
            results = (await info())["comparisons"]
            if results:
                break
            await asyncio.sleep(0.1)
        assert (
            len(results) == 1
            and results[0]["request"] == h["X-Request-ID"]
            and results[0]["candidate"] == "groq"
            and results[0]["match"]
            and results[0]["tokens"] == 16
        ), results
        await chat("Explain optical fibers.")
        await chat("Review mail test@example.com")
        await asyncio.sleep(0.2)
        assert len((await info())["comparisons"]) == 1
        await post("/admin/update", dict(team=1, shadow_pct=0))
        new = (await post("/admin/key", dict(team=1)))[0]["api_key"]
        from core import digest

        await post("/admin/revoke-id", dict(team=1, key_id=digest(new)[:16]))
        await chat("Revoked", new, 401)
        print(
            "MiniLM paraphrase, changed topic, team isolation, shadow sample, exclusions and key revocation passed"
        )
        print("Integration checks passed")
        step(
            "11. Run 50 concurrent streams and measure p95 overhead. Keep the dashboard open."
        )
        burst = True
        start = time.monotonic()
        results = await asyncio.gather(
            *(chat("stream " + str(i), stream=True) for i in range(50))
        )
        elapsed = time.monotonic() - start
        ids = {h["X-Request-ID"] for _, h in results}
        rows = await traced(ids)
        assert len(rows) == 50 and all(x["tokens"] == 16 for x in rows)
        print(
            "50 streams, elapsed seconds",
            round(elapsed, 3),
            "p95 ms",
            round(sorted(x["ms"] for x in rows)[47], 3),
            "p95 gateway overhead ms",
            round(
                sorted(x["ms"] - x["upstream_ms"] + x["relay_ms"] for x in rows)[47], 3
            ),
        )


with tempfile.TemporaryDirectory() as folder:
    os.environ.update(
        DB=folder + "/test.db",
        ADMIN_KEY="local",
        DEMO="1",
        EVAL_HOOKS="1",
        TIMEOUT="1",
        COOLDOWN="2",
    )
    with test_server():
        asyncio.run(test())
        step(
            "Finished. Review the dashboard now. Exiting removes this temporary database."
        )
