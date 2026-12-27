import hashlib
import json
import os
import re
import secrets
import sqlite3

from aiohttp import web

env = os.getenv
hooks = env("EVAL_HOOKS") == "1"
demo = env("DEMO") == "1"
models = {
    "gemini": env("GEMINI_MODEL", "gemini-3.1-flash-lite"),
    "groq": env("GROQ_MODEL", "qwen/qwen3.8-27b"),
}
urls = {
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "groq": "https://api.groq.com/openai/v1",
}
rates = json.loads(env("INR_PER_MILLION", '{"gemini":[13,52],"groq":[51,68]}'))
base = "http://127.0.0.1:8080"


def connection():
    backend = env("TOMATO_STORAGE", "sqlite")
    if backend == "postgres":
        from postgres_store import Postgres
        return Postgres()
    if backend != "sqlite":
        raise ValueError("Unknown TOMATO_STORAGE")
    d = sqlite3.connect(env("DB", "tomato.db"), isolation_level=None)
    d.row_factory = sqlite3.Row
    d.execute("pragma synchronous=normal")
    return d


def setup():
    d = connection()
    d.executescript("""
 pragma journal_mode=wal;
 create table if not exists teams(id integer primary key,config text,tokens integer default 0,spent real default 0);
 create table if not exists keys(hash text primary key,team int);
 create table if not exists prompts(team int,name text,v int,body text,live int,primary key(team,name,v));
 create table if not exists jobs(id integer primary key,team int,status text,data text,result text);
 create table if not exists comparisons(id integer primary key,data text);
 create table if not exists traces(id integer primary key,data text);
 create table if not exists orders(team int,num int,state text,primary key(team,num));
 """)
    d.close()


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def issue(d, team):
    key = "tm_" + secrets.token_urlsafe(32)
    d.execute("insert into keys values(?,?)", (digest(key), team))
    return key


def bearer(r):
    return (
        r.headers.get("Authorization", "")[7:]
        if r.headers.get("Authorization", "").startswith("Bearer ")
        else ""
    )


def auth(d, key):
    return d.execute(
        "select teams.* from teams join keys on team=id where hash=?", (digest(key),)
    ).fetchone()


class Problem(Exception):
    pass


def require(ok, msg="invalid_request", status=400):
    if not ok:
        raise Problem(status, msg)


def error(status, msg):
    return web.json_response(
        {"error": {"message": msg, "type": msg, "code": status}},
        status=status,
        headers={"Retry-After": "60"} if status == 429 else {},
    )


@web.middleware
async def errors(r, handler):
    try:
        return await handler(r)
    except Problem as e:
        return error(*e.args)
    except web.HTTPException:
        raise
    except (KeyError, ValueError, TypeError, AttributeError, IndexError):
        return error(400, "invalid_request")
    except Exception:
        return error(500, "internal_error")


patterns = [
    (r"[\w.+-]+@[\w.-]+\.\w+", "EMAIL"),
    (r"(?<!\w)[a-z]{5}\d{4}[a-z](?!\w)", "PAN"),
    (r"(?<!\d)(?:\+?91[ -]?)?[6-9]\d{4}[ -]?\d{5}(?!\d)", "PHONE"),
    (r"(?<!\d)\d{4}[ -]?\d{4}[ -]?\d{4}(?!\d)", "AADHAAR"),
    (r"(?<!\d)(?:\+\d{1,3}[ .-]?)?\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}(?!\d)", "PHONE"),
]


def clean(x):

    if isinstance(x, list):
        return [clean(v) for v in x]
    if isinstance(x, dict):
        return {clean(k): clean(v) for k, v in x.items()}
    if isinstance(x, str):
        for pat, label in patterns:
            x = re.sub(pat, "[" + label + "]", x, flags=re.I)
    return x


def render(d, team, p):
    row = d.execute(
        "select * from prompts where team=? and name=? and "
        + ("v=?" if "version" in p else "live=?"),
        (team, p["name"], p.get("version", 1)),
    ).fetchone()
    require(row, "unknown_prompt")
    return re.sub(r"{{(\w+)}}", lambda m: str(p["variables"][m[1]]), row["body"]), row[
        "v"
    ]
