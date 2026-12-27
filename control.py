import math
from pathlib import Path

from core import (
    bearer,
    clean,
    connection,
    demo,
    digest,
    env,
    errors,
    hooks,
    issue,
    json,
    models,
    require,
    secrets,
    web,
)

defaults = dict(
    rpm=120,
    budget_inr=100,
    token_budget=1000000,
    blocked_topics=[],
    policy="cheapest",
    routes={},
    ttl=300,
    threshold=0.95,
    shadow_pct=0,
)


def config(args, old=defaults):
    c = {**defaults, **old, **{k: args[k] for k in defaults if k in args}}
    require(
        all(
            type(c[k]) == int and 0 <= c[k] < 10**12
            for k in ("rpm", "ttl", "token_budget")
        )
    )
    require(type(c["shadow_pct"]) == int and 0 <= c["shadow_pct"] <= 100)
    require(0 <= c["threshold"] <= 1 and 0 <= c["budget_inr"] < 10**10)
    require(
        all(
            x in ("cheapest", "fastest", "quality", "ab")
            for x in [c["policy"], *c["routes"].values()]
        )
    )
    require(
        isinstance(c["blocked_topics"], list)
        and all(isinstance(s, str) and s for s in c["blocked_topics"])
    )
    return json.dumps(c)


def report():
    rows = [
        json.loads(r[0])
        for r in db.execute("select data from traces order by id desc limit 10000")
    ]

    def metrics(group):
        times = sorted(x["ms"] for x in group)
        n = len(times)

        def pct(k):
            return round(times[math.ceil(k * n) - 1], 2) if n else 0

        return dict(
            requests=n,
            p50=pct(0.5),
            p95=pct(0.95),
            error_pct=round(100 * sum(x["status"] >= 400 for x in group) / (n or 1), 2),
            hit_pct=round(
                100
                * sum(x["hit"] for x in group)
                / (sum(x["eligible"] for x in group) or 1),
                2,
            ),
            inr=round(sum(x["inr"] for x in group), 6),
        )

    teams = [
        dict(
            **dict(r),
            key_ids=[
                k[0]
                for k in db.execute(
                    "select substr(hash,1,16) from keys where team=?", (r["id"],)
                )
            ],
            key_count=db.execute(
                "select count(*) from keys where team=?", (r["id"],)
            ).fetchone()[0],
        )
        for r in db.execute("select * from teams")
    ]
    return dict(
        metrics=metrics(rows),
        providers=models,
        hooks=hooks,
        comparisons=[
            json.loads(r[0])
            for r in db.execute(
                "select data from comparisons order by id desc limit 100"
            )
        ],
        cache=dict(
            eligible=sum(x["eligible"] for x in rows),
            hits=sum(x["hit"] for x in rows),
            saved_tokens=sum(x.get("saved_tokens", 0) for x in rows),
        ),
        guardrails=dict(
            redacted=sum(x.get("redacted", False) for x in rows),
            blocked=sum(x.get("error") == "blocked_topic" for x in rows),
            repairs=sum(x.get("repair", False) for x in rows),
        ),
        arms={
            p: metrics([x for x in rows if x.get("arm") == p and x["route"] == "ab"])
            for p in models
        },
        teams=teams,
        traces=rows[:100],
        prompts=[dict(r) for r in db.execute("select * from prompts")],
        jobs=[
            dict(r)
            for r in db.execute(
                "select id,team,status,result from jobs order by id desc limit 20"
            )
        ],
        demo=demo,
    )


async def api(r):
    path = r.path
    if path == "/demo":
        if r.method not in ("GET", "HEAD"):
            raise web.HTTPMethodNotAllowed(r.method, ["GET", "HEAD"])
        return web.Response(
            text=Path(__file__).with_name("demo.html").read_text(encoding="utf-8"),
            content_type="text/html",
        )
    if path == "/":
        return web.Response(
            text=Path("index.html").read_text(encoding="utf-8"),
            content_type="text/html",
        )
    test = hooks and path in ("/api/eval/team", "/api/eval/providers")
    if not test:
        require(
            secrets.compare_digest(bearer(r), env("ADMIN_KEY")), "admin_required", 401
        )
    if r.method == "GET":
        if path == "/api/eval/providers" and test:
            return web.json_response(dict(providers=list(models)))
        if path == "/admin":
            return web.json_response(report())
        raise web.HTTPNotFound()
    require(r.method == "POST")
    a = await r.json() if r.can_read_body else {}
    if path == "/api/eval/team" and test or path == "/admin/team":
        team = db.execute("insert into teams(config) values(?) returning id", (config(a),)).fetchone()[0]
        key = issue(db, team)
        return web.json_response(
            dict(api_key=key) if test else dict(team=team, api_key=key)
        )
    team = int(a["team"])
    row = db.execute("select config from teams where id=?", (team,)).fetchone()
    require(row)
    if path == "/admin/key":
        return web.json_response(dict(api_key=issue(db, team)))
    if path == "/admin/revoke-id":
        prefix = a["key_id"]
        require(isinstance(prefix, str) and len(prefix) == 16)
        require(
            db.execute(
                "delete from keys where team=? and substr(hash,1,16)=?", (team, prefix)
            ).rowcount
            == 1,
            "unknown_key",
        )
    elif path == "/admin/revoke":
        db.execute(
            "delete from keys where team=? and hash=?", (team, digest(a["api_key"]))
        )
    elif path == "/admin/update":
        db.execute(
            "update teams set config=? where id=?",
            (config(a, json.loads(row[0])), team),
        )
    elif path == "/admin/prompt":
        name = a["name"]
        v = db.execute(
            "select coalesce(max(v),0)+1 from prompts where team=? and name=?",
            (team, name),
        ).fetchone()[0]
        db.execute(
            "insert into prompts values(?,?,?,?,?)",
            (team, name, v, clean(a["body"]), int(v == 1)),
        )
        return web.json_response(dict(version=v))
    elif path == "/admin/promote":
        require(
            db.execute(
                "select 1 from prompts where team=? and name=? and v=?",
                (team, a["name"], a["version"]),
            ).fetchone()
        )
        db.execute(
            "update prompts set live=case when v=? then 1 else 0 end where team=? and name=?",
            (a["version"], team, a["name"]),
        )
    elif path == "/admin/run":
        require(0 < len(a["dataset"]) <= 100 and len(a["versions"]) == 2)
        for v in a["versions"]:
            require(
                db.execute(
                    "select 1 from prompts where team=? and name=? and v=?",
                    (team, a["name"], v),
                ).fetchone(),
                "save_both_versions_first",
            )
        return web.json_response(
            dict(
                job=db.execute(
                    "insert into jobs(team,status,data) values(?,'queued',?) returning id",
                    (team, json.dumps(clean(a))),
                ).fetchone()[0]
            )
        )
    else:
        raise web.HTTPNotFound()
    return web.json_response(dict(ok=True))


def run():
    global db
    db = connection()
    app = web.Application(middlewares=[errors])
    app.router.add_route("*", "/{path:.*}", api)
    web.run_app(app, host="127.0.0.1", port=8081, access_log=None, handle_signals=False)
