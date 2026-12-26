import asyncio
import time

from core import json, secrets, web


async def mock(r):
    b = await r.json()
    msgs = b["messages"]
    s = msgs[-1]["content"]
    p = r.match_info["provider"]
    if s in ("429", "500") and p == "gemini":
        return web.Response(status=int(s))
    if s == "slow" and p == "gemini":
        await asyncio.sleep(3)
    answer = s
    if s.startswith("Repair the previous"):
        answer = '{"ok":true}'
    if s.startswith("Classify"):
        answer = "approve" if "damaged" in s else "deny"
    message = dict(role="assistant", content=answer)
    if b.get("tools") and (msgs[-1]["role"] == "user" or s == "eligible"):
        index = int(s == "eligible")
        message.update(
            content=None,
            tool_calls=[
                dict(
                    id="call_" + str(index),
                    type="function",
                    function=dict(
                        name=b["tools"][index]["function"]["name"],
                        arguments=json.dumps(
                            dict(order_id=102 if "102" in str(msgs) else 101)
                        ),
                    ),
                )
            ],
        )
    finish = "tool_calls" if "tool_calls" in message else "stop"
    meta = dict(
        id="chatcmpl-" + secrets.token_hex(6),
        created=int(time.time()),
        model=b["model"],
    )
    usage = dict(prompt_tokens=12, completion_tokens=4, total_tokens=16)
    if not b.get("stream"):
        return web.json_response(
            dict(
                **meta,
                object="chat.completion",
                choices=[dict(index=0, message=message, finish_reason=finish)],
                usage=usage,
            )
        )
    stream = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
    await stream.prepare(r)
    if "tool_calls" in message:
        message["tool_calls"][0]["index"] = 0
    for delta, end in [
        (dict(role="assistant"), None),
        (message, None),
        ({}, finish),
        (None, None),
    ]:
        chunk = dict(
            **meta,
            object="chat.completion.chunk",
            choices=[]
            if delta is None
            else [dict(index=0, delta=delta, finish_reason=end)],
            usage=usage if delta is None else None,
        )
        if p == "groq" and delta is None:
            chunk["x_groq"] = {"usage": chunk.pop("usage")}
        await stream.write(("data: " + json.dumps(chunk) + "\n\n").encode())
        await asyncio.sleep(0.005)
    await stream.write(b"data: [DONE]\n\n")
    return stream


def run():
    app = web.Application()
    app.router.add_post("/{provider}", mock)
    web.run_app(app, host="127.0.0.1", port=8082, access_log=None, handle_signals=False)
