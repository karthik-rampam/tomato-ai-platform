import asyncio
import time
import os

import aiohttp

from core import base, connection, digest, issue, json, models


def trace(q):
    d = connection()
    while True:
        item = q.get()
        sql = (
            "insert into comparisons(data) values(?)"
            if item.pop("_shadow", False)
            else "insert into traces(data) values(?)"
        )
        d.execute(sql, (json.dumps(item),))


async def evaluate():
    d = connection()
    pg = os.getenv("TOMATO_STORAGE") == "postgres"
    if not pg:
        d.execute("update jobs set status='interrupted' where status='running'")
    async with aiohttp.ClientSession() as client:
        while True:
            job = d.execute(
                "select * from jobs where status='queued' order by id limit 1"
            ).fetchone()
            if not job:
                await asyncio.sleep(3 if pg else 0.2)
                continue
            if not d.execute(
                "update jobs set status='running' where id=? and status='queued' returning id",
                (job["id"],),
            ).fetchone():
                continue
            a = json.loads(job["data"])
            key = issue(d, job["team"])
            results = []
            status = "done"
            try:
                for v in a["versions"]:
                    for p in models:
                        correct = failed = 0
                        cost = ms = 0
                        for case in a["dataset"]:
                            start = time.monotonic()
                            async with client.post(
                                base + "/v1/chat/completions",
                                headers={
                                    "Authorization": "Bearer " + key,
                                    "Cache-Control": "no-cache",
                                },
                                json=dict(
                                    model=p,
                                    temperature=0,
                                    prompt=dict(
                                        name=a["name"],
                                        version=v,
                                        variables=case["variables"],
                                    ),
                                ),
                            ) as res:
                                data = await res.json()
                                ms += (time.monotonic() - start) * 1000
                                cost += float(res.headers.get("X-Tomato-Cost-INR", 0))
                                if (
                                    res.status != 200
                                    or res.headers["X-Tomato-Provider"] != p
                                ):
                                    failed += 1
                                else:
                                    correct += (
                                        data["choices"][0]["message"]["content"]
                                        .strip()
                                        .casefold()
                                        == case["expected"].strip().casefold()
                                    )
                        n = len(a["dataset"])
                        results.append(
                            dict(
                                version=v,
                                model=models[p],
                                accuracy=correct / n,
                                errors=failed,
                                mean_ms=round(ms / n, 2),
                                inr=round(cost, 7),
                            )
                        )
            except Exception:
                status = "failed"
            finally:
                d.execute("delete from keys where hash=?", (digest(key),))
                d.execute(
                    "update jobs set status=?,result=? where id=?",
                    (status, json.dumps(results), job["id"]),
                )


def eval_worker():
    asyncio.run(evaluate())
