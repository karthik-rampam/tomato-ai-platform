import asyncio
import getpass
import sys

import aiohttp

from core import Problem, auth, base, connection, json, os, require


async def refund(key, num):
    d = connection()
    try:
        row = auth(d, key)
        require(row, "invalid_key", 401)
        return await resolve(d, row["id"], key, num)
    finally:
        d.close()


async def resolve(d, team, key, num):
    require(num in (101, 102))
    d.execute(
        "insert into orders values(?,?,?) on conflict(team,num) do nothing",
        (team, num, "eligible" if num == 101 else "expired"),
    )
    messages = [
        dict(
            role="system",
            content="Look up the order first. Call refund only if eligible. Report the final state in one sentence.",
        ),
        dict(role="user", content=f"Please refund order {num}"),
    ]
    tools = [
        dict(
            type="function",
            function=dict(
                name=name,
                description=desc,
                parameters=dict(
                    type="object",
                    properties={"order_id": {"type": "integer"}},
                    required=["order_id"],
                    additionalProperties=False,
                ),
            ),
        )
        for name, desc in [
            ("lookup", "Read refund eligibility"),
            ("refund", "Issue the eligible refund"),
        ]
    ]
    checked = False
    state = None
    ids = []
    providers = []
    tokens = 0
    fallback = False
    async with aiohttp.ClientSession() as client:
        for _ in range(5):
            async with client.post(
                base + "/v1/chat/completions",
                headers={"Authorization": "Bearer " + key, "X-Tomato-Route": "refund"},
                json=dict(model="auto", messages=messages, tools=tools, temperature=0),
            ) as r:
                if r.status >= 400:
                    raise Problem(r.status, "refund_gateway_error")
                providers.append(r.headers["X-Tomato-Provider"])
                fallback |= r.headers.get("X-Tomato-Fallback") == "true"
                ids.append(r.headers["X-Request-ID"])
                reply = await r.json()
                tokens += reply["usage"]["total_tokens"]
                m = reply["choices"][0]["message"]
                messages.append(m)
                if not m.get("tool_calls"):
                    require(checked and state != "eligible", "unresolved_order")
                    return dict(
                        answer=m["content"],
                        state=state,
                        traces=ids,
                        providers=providers,
                        tokens=tokens,
                        fallback=fallback,
                    )
                for call in m["tool_calls"]:
                    f = call["function"]
                    require(json.loads(f["arguments"]) == {"order_id": num})
                    if f["name"] == "lookup":
                        checked = True
                    else:
                        require(checked and f["name"] == "refund")
                        d.execute(
                            "update orders set state='refunded' where team=? and num=? and state='eligible'",
                            (team, num),
                        )
                    state = d.execute(
                        "select state from orders where team=? and num=?", (team, num)
                    ).fetchone()[0]
                    messages.append(
                        dict(role="tool", tool_call_id=call["id"], content=state)
                    )
    raise Problem(502, "refund_step_limit")


if __name__ == "__main__":
    print(
        asyncio.run(
            refund(
                os.environ.get("TEAM_KEY")
                or getpass.getpass("Tomato team key: ").strip(),
                int(sys.argv[1]),
            )
        )
    )
