import asyncio
import queue
import time
import uuid
from collections import defaultdict, deque
from copy import deepcopy
from time import perf_counter as clock

import aiohttp
from jsonschema import Draft202012Validator

from agent import refund
from core import (
    Problem,
    auth,
    base,
    bearer,
    clean,
    connection,
    demo,
    digest,
    env,
    error,
    errors,
    hooks,
    json,
    models,
    rates,
    re,
    render,
    require,
    secrets,
    urls,
    web,
)
from semantic import load, lookup

windows = defaultdict(deque)
holds = defaultdict(lambda: [0, 0])
latency = {"gemini": 1.0, "groq": 0.4}
breakers = defaultdict(lambda: [0, 0])


def reserve(row, c, b, p, t):
    # Single event loop, no await between balance read and reservation.
    n = len(json.dumps(b, ensure_ascii=False).encode()) + 32
    out = b.get("max_completion_tokens", b.get("max_tokens", 512))
    require(type(out) == int and out > 0 and b.get("n", 1) == 1)
    i, o = rates[p]
    held = holds[row["id"]]
    cap = min(
        out,
        c["token_budget"] - row["tokens"] - held[0] - n,
        int(((c["budget_inr"] - row["spent"] - held[1]) * 1e6 - n * i) / o),
    )
    require(cap > 0, "budget_exhausted", 429)
    b["max_completion_tokens" if "max_completion_tokens" in b else "max_tokens"] = cap
    cost = (n * i + cap * o) / 1e6
    held[0] += n + cap
    held[1] += cost

    def settle(usage):
        held[0] -= n + cap
        held[1] -= cost
        if usage:
            tokens = usage["total_tokens"]
            paid = (usage["prompt_tokens"] * i + usage["completion_tokens"] * o) / 1e6
            db.execute(
                "update teams set tokens=tokens+?,spent=spent+? where id=?",
                (tokens, paid, row["id"]),
            )
            t["tokens"] += tokens
            t["inr"] += paid

    return settle


def headers(t):
    return {
        "X-Request-ID": t["id"],
        "X-Tomato-Mode": "demo" if demo else "live",
        "X-Tomato-Provider": t["provider"],
        "X-Tomato-Fallback": str(t["fallback"]).lower(),
        "X-Tomato-Cache": "HIT" if t["hit"] else "MISS",
        "X-Tomato-Cost-INR": str(t["inr"]),
    }


async def relay(r, res, t, state):
    stream = web.StreamResponse(
        headers={
            **headers(t),
            "Content-Type": "text/event-stream",
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        }
    )

    async def forward(line):
        # Keep draining the upstream after a disconnect for accurate billing.
        if t["status"] == 499:
            return
        try:
            await stream.write(line + b"\n")
        except OSError:
            t["status"] = 499

    async for line in res.content:
        chunk_start = clock()
        if not line.startswith(b"data:"):
            continue
        data = line[5:].strip()
        if data == b"[DONE]":
            if not state.get("usage") or "stream" not in state:
                raise IOError()
            await forward(line)
            t["relay_ms"] += (clock() - chunk_start) * 1000
            return stream
        obj = json.loads(data)
        if obj.get("error"):
            raise IOError()
        u = obj.get("usage") or (obj.get("x_groq") or {}).get("usage")
        if u:
            state["usage"] = u
        if "stream" not in state:
            stream.headers.pop("X-Tomato-Cost-INR", None)
            await stream.prepare(r)
            state["stream"] = stream
        await forward(line)
        t["relay_ms"] += (clock() - chunk_start) * 1000
    raise IOError()


def provider_body(b, provider):
    # Gemini signs tool calls. Keep the signature on the Google round trip only.
    body = deepcopy(b)
    body["model"] = models[provider]
    for m in body["messages"]:
        if m.get("role") == "assistant":
            m.pop("reasoning", None)
            m.pop("reasoning_content", None)
            if provider == "groq":
                m.pop("extra_content", None)
                for call in m.get("tool_calls") or []:
                    call.pop("extra_content", None)
    return body


def diagnostic(exc, stage):
    # Never print exception strings, credentials, URLs, prompts or provider bodies.
    if isinstance(exc, aiohttp.ClientConnectorCertificateError):
        return "certificate_validation_failed"
    if isinstance(exc, aiohttp.ClientConnectorDNSError):
        return "dns_lookup_failed"
    if isinstance(exc, TimeoutError):
        return "timeout_" + stage
    if isinstance(exc, aiohttp.ClientSSLError):
        return "tls_handshake_failed"
    if isinstance(exc, aiohttp.ClientConnectorError):
        return f"connection_failed_errno_{exc.errno}"
    if isinstance(exc, json.JSONDecodeError):
        return "invalid_json"
    return stage + "_" + type(exc).__name__


async def upstream(r, b, t, order, chaos, c):
    for index, p in enumerate(order):
        t.update(provider=p, fallback=bool(index))
        if chaos == "fail-provider=" + p:
            continue
        cb = breakers[p]
        if cb[1] > clock():
            if not demo:
                print(f"[Tomato] {p} skipped: circuit_open", flush=True)
            continue
        for attempt in range(2):
            body = provider_body(b, p)
            row = db.execute("select * from teams where id=?", (t["team"],)).fetchone()
            settle = reserve(row, c, body, p, t)
            if cb[1]:
                cb[1] = float("inf")
            stage = "connect_or_headers"
            http = None
            state = {}
            start = clock()
            t["attempts"] += 1
            try:
                url = (
                    base.replace("8080", "8082") + "/" + p
                    if demo
                    else urls[p] + "/chat/completions"
                )
                key = "" if demo else env(p.upper() + "_API_KEY")
                async with client.post(
                    url,
                    json=body,
                    headers={"Authorization": "Bearer " + key},
                    allow_redirects=False,
                ) as res:
                    http = res.status
                    stage = "http_status"
                    if res.status >= 400 and not demo:
                        print(
                            f"{p} HTTP {res.status} for {models[p]} (request {t['id']})",
                            flush=True,
                        )
                    if res.status in (429, 408, 401, 403, 404) or res.status >= 500:
                        raise IOError()
                    if res.status >= 400:
                        cb[:] = [0, 0]
                        raise Problem(400, "provider_rejected_request")
                    if body.get("stream"):
                        stage = "stream"
                        result = await relay(r, res, t, state)
                    else:
                        stage = "read_json"
                        result = await res.json(content_type=None)
                        if not isinstance(result, dict):
                            raise ValueError()
                        stage = "missing_usage"
                        usage = result.get("usage")
                        if not isinstance(usage, dict) or not all(
                            type(usage.get(k)) is int and usage[k] >= 0
                            for k in (
                                "prompt_tokens",
                                "completion_tokens",
                                "total_tokens",
                            )
                        ):
                            raise ValueError()
                        state["usage"] = usage
                        stage = "empty_choices"
                        if not result.get("choices"):
                            raise IOError()
                    latency[p] = 0.8 * latency[p] + 0.2 * (clock() - start)
                    cb[:] = [0, 0]
                    return result
            except (aiohttp.ClientError, OSError, ValueError, KeyError) as exc:
                if not demo:
                    reason = diagnostic(exc, stage)
                    print(
                        f"[Tomato] {p} attempt={attempt + 1} HTTP={http or 'none'} reason={reason} elapsed={clock() - start:.2f}s",
                        flush=True,
                    )
                cb[0] += 1
                if cb[0] >= 3:
                    cb[1] = clock() + float(env("COOLDOWN", "15"))
                if "stream" in state:
                    t["status"] = 502
                    try:
                        await state["stream"].write(
                            b'data: {"error":{"message":"stream_interrupted"}}\n\n'
                        )
                    except OSError:
                        pass
                    return state["stream"]
                if cb[1]:
                    break
            finally:
                t["upstream_ms"] += (clock() - start) * 1000
                settle(state.get("usage"))
            if attempt == 0:
                await asyncio.sleep(0.08)
    raise Problem(503, "providers_unavailable")


pending = set()


async def compare_shadow(primary, body, answer, key, candidate):
    # Never call the public handler recursively or run tools. One extra call maximum.
    record = dict(
        _shadow=True,
        request=primary["id"],
        team=primary["team"],
        primary=primary["provider"],
        candidate=candidate,
        primary_ms=round(primary["upstream_ms"], 2),
        primary_inr=round(primary["inr"], 8),
        status="failed",
        tokens=0,
        inr=0,
        match=None,
    )
    start = clock()
    try:
        row = auth(db, key)
        require(row, "revoked", 401)
        c = json.loads(row["config"])
        require(c.get("shadow_pct", 0) > 0, "disabled")
        window = windows[digest(key)]
        while window and window[0] <= clock() - 60:
            window.popleft()
        require(len(window) < c["rpm"], "rate_limit", 429)
        require(breakers[candidate][1] == 0, "circuit_open", 503)
        request = provider_body(body, candidate)
        settle = reserve(row, c, request, candidate, record)
        usage = None
        try:
            window.append(clock())
            url = (
                base.replace("8080", "8082") + "/" + candidate
                if demo
                else urls[candidate] + "/chat/completions"
            )
            credential = "" if demo else env(candidate.upper() + "_API_KEY")
            async with client.post(
                url,
                json=request,
                headers={"Authorization": "Bearer " + credential},
                allow_redirects=False,
            ) as res:
                record["status"] = res.status
                if res.status != 200:
                    return
                data = await res.json(content_type=None)
                usage = data["usage"]

                def normalize(response):
                    return " ".join(
                        response["choices"][0]["message"]["content"].casefold().split()
                    )

                record["match"] = normalize(answer) == normalize(data)
        finally:
            settle(usage)
    except Problem as e:
        record["status"] = e.args[1]
    except Exception:
        record["status"] = "failed"
    finally:
        record["candidate_ms"] = round((clock() - start) * 1000, 2)
        try:
            events.put_nowait(record)
        except queue.Full:
            pass


async def handle(r, t):
    key = bearer(r)
    row = auth(db, key)
    require(row, "invalid_key", 401)
    team = t["team"] = row["id"]
    c = json.loads(row["config"])
    window = windows[digest(key)]
    while window and window[0] <= clock() - 60:
        window.popleft()
    require(len(window) < c["rpm"], "rate_limit", 429)
    window.append(clock())
    raw = await r.json()
    if "prompt" in raw:
        content, t["version"] = render(db, team, raw.pop("prompt"))
        raw["messages"] = [{"role": "user", "content": content}]
    require(raw["messages"] and isinstance(raw["messages"], list))
    require(
        not any(
            x.casefold() in json.dumps(raw, ensure_ascii=False).casefold()
            for x in c["blocked_topics"]
        ),
        "blocked_topic",
        403,
    )
    b = clean(raw)
    t["redacted"] = b != raw
    # Preserve only opaque base64 signatures. All argument text stays redacted.
    for src, dst in zip(raw["messages"], b["messages"]):
        if src.get("role") != "assistant":
            continue
        pairs = [
            (src, dst),
            *zip(src.get("tool_calls") or [], dst.get("tool_calls") or []),
        ]
        for original, filtered in pairs:
            google = (original.get("extra_content") or {}).get("google", {})
            sig = google.get("thought_signature")
            if isinstance(sig, str) and re.fullmatch(r"[A-Za-z0-9+/=_-]{24,}", sig):
                filtered["extra_content"]["google"]["thought_signature"] = sig
    require(not ("max_tokens" in b and "max_completion_tokens" in b))
    model = b.pop("model", "auto")
    route = r.headers.get("X-Tomato-Route", "default")
    policy = t["route"] = c["routes"].get(route, c["policy"])
    first = next((p for p, m in models.items() if model in (p, m)), None)
    if not first:
        if policy == "ab":
            first = secrets.choice(list(models))
        elif policy == "fastest":
            first = min(models, key=latency.get)
        elif policy == "quality":
            first = "gemini"
        else:
            first = min(models, key=lambda p: sum(rates[p]))
    order = [first] + [p for p in models if p != first]
    t["arm"] = first
    chaos = r.headers.get("X-Tomato-Chaos", "") if hooks else ""
    validator = None
    if b.get("response_format", {}).get("type") == "json_schema":
        require(
            not b.get("stream") and not b.get("tools"), "schema_requires_nonstream_text"
        )
        schema = b.pop("response_format")["json_schema"]["schema"]
        require(
            '"$ref"' not in json.dumps(schema)
            and '"$dynamicRef"' not in json.dumps(schema)
        )
        try:
            Draft202012Validator.check_schema(schema)
        except Exception:
            raise Problem(400, "bad_schema")
        validator = Draft202012Validator(schema)
        b["messages"].insert(
            0,
            {
                "role": "system",
                "content": "Return only JSON matching " + json.dumps(schema),
            },
        )
    if not b.get("stream"):
        b.setdefault("temperature", 0)
    if b.get("stream"):
        b["stream_options"] = {"include_usage": True}
    save = None
    msg = b["messages"]
    if (
        not chaos
        and validator is None
        and len(msg) == 1
        and set(msg[0]) == {"role", "content"}
        and msg[0]["role"] == "user"
        and set(b) <= {"messages", "temperature", "stream"}
        and b.get("temperature", 0) == 0
        and raw["messages"] == msg
        and c["ttl"]
        and r.headers.get("Cache-Control") != "no-cache"
    ):
        s = msg[0]["content"]
        if (
            isinstance(s, str)
            and len(s) < 300
            and not re.search(r"\d|today|now|current|my |weather|time", s, re.I)
        ):
            t["eligible"] = True
            hit, save = await lookup(
                (team, first, row["config"], t.get("version"), policy, route), s, c, t
            )
            if hit:
                t.update(hit=True, provider=first)
                return web.json_response(
                    dict(
                        hit,
                        id="chatcmpl-" + t["id"],
                        usage=dict(
                            prompt_tokens=0, completion_tokens=0, total_tokens=0
                        ),
                    ),
                    headers=headers(t),
                )
    for turn in range(2):
        result = await upstream(r, b, t, order, chaos, c)
        if b.get("stream"):
            return result
        if validator is not None:
            try:
                if validator.is_valid(
                    json.loads(result["choices"][0]["message"]["content"])
                ):
                    break
            except (ValueError, TypeError):
                pass
            if turn:
                raise Problem(422, "invalid_output")
            t["repair"] = True
            msg.extend(
                [
                    clean(result["choices"][0]["message"]),
                    {
                        "role": "user",
                        "content": "Repair the previous answer. Return valid JSON only.",
                    },
                ]
            )
        else:
            break
    if (
        save
        and len(json.dumps(result)) < 16384
        and not t["fallback"]
        and result["choices"][0]["finish_reason"] == "stop"
        and clean(result["choices"]) == result["choices"]
    ):
        save(result)
    if (
        not chaos
        and not t["fallback"]
        and validator is None
        and not t["redacted"]
        and len(msg) == 1
        and msg[0]["role"] == "user"
        and isinstance(msg[0].get("content"), str)
        and set(b) <= {"messages", "temperature", "stream"}
        and r.headers.get("Cache-Control") != "no-cache"
        and len(pending) < 8
        and secrets.randbelow(100) < c.get("shadow_pct", 0)
    ):
        task = asyncio.create_task(compare_shadow(t.copy(), b, result, key, order[1]))
        pending.add(task)
        task.add_done_callback(pending.discard)
    return web.json_response(result, headers=headers(t))


async def chat(r):
    start = clock()
    t = dict(
        id=uuid.uuid4().hex,
        ts=time.time(),
        team=None,
        provider="",
        route="",
        tokens=0,
        inr=0,
        hit=False,
        eligible=False,
        fallback=False,
        status=200,
        attempts=0,
        relay_ms=0,
        upstream_ms=0,
    )
    try:
        res = await handle(r, t)
    except Problem as e:
        t["error"] = e.args[1]
        res = error(*e.args)
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        res = error(400, "invalid_request")
    except Exception:
        res = error(500, "internal_error")
    if not res.prepared:
        res.headers["X-Tomato-Mode"] = "demo" if demo else "live"
        res.headers.update(headers(t))
    t.update(ms=(clock() - start) * 1000, status=max(res.status, t["status"]))
    try:
        events.put_nowait(t)
    except queue.Full:
        pass
    return res


async def refund_request(r):
    payload = await r.json()
    num = payload.get("order_id")
    require(type(num) is int and num in (101, 102), "invalid_order")
    try:
        result = await refund(bearer(r), num)
    except (aiohttp.ClientError, TimeoutError):
        raise Problem(502, "refund_unavailable")
    return web.json_response(
        result,
        headers={
            "Cache-Control": "no-store",
            "X-Tomato-Mode": "demo" if demo else "live",
        },
    )


async def proxy(r):
    async with client.request(
        r.method,
        "http://127.0.0.1:8081" + r.path,
        data=await r.read(),
        headers={"Authorization": r.headers.get("Authorization", "")},
        allow_redirects=False,
    ) as res:
        return web.Response(
            body=await res.read(), status=res.status, content_type=res.content_type
        )


async def run(q):
    global db, events, client
    load()
    events = q
    db = connection()
    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=60, sock_read=float(env("TIMEOUT", "12")))
    ) as client:
        app = web.Application(middlewares=[errors])
        app.router.add_post("/v1/chat/completions", chat)
        app.router.add_post("/api/refund", refund_request)
        app.router.add_route("*", "/{path:.*}", proxy)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        await web.TCPSite(runner, env("HOST", "127.0.0.1"), 8080).start()
        await asyncio.Event().wait()
