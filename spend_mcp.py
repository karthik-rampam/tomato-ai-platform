"""Read-only stdio MCP service. Only exposes aggregated team spend."""

import os
import sqlite3
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from mcp.server.fastmcp import FastMCP

server = FastMCP("Tomato spend")


@server.tool()
def top_spender_yesterday() -> dict[str, object]:
    """Which team spent the most yesterday in Indian Standard Time?"""
    end = datetime.now(ZoneInfo("Asia/Kolkata")).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    start = end - timedelta(days=1)
    pg = os.getenv("TOMATO_STORAGE") == "postgres"
    if pg:
        from postgres_store import Postgres
    db = Postgres() if pg else sqlite3.connect("file:" + os.getenv("DB", "tomato.db") + "?mode=ro", uri=True)
    try:
        row = db.execute(
            """select team, sum(inr) from (
                select (data::jsonb->>'team')::bigint as team,
                       (data::jsonb->>'inr')::double precision as inr,
                       (data::jsonb->>'ts')::double precision as ts from traces
            ) t where ts>=? and ts<? and team is not null
            group by team order by sum(inr) desc,team limit 1""" if pg else
            """select json_extract(data,'$.team') as team,sum(json_extract(data,'$.inr')) as inr from traces where json_extract(data,'$.ts')>=? and json_extract(data,'$.ts')<? and json_extract(data,'$.team') is not null group by team order by inr desc,team limit 1""",
            (start.timestamp(), end.timestamp()),
        ).fetchone()
        return dict(
            date=start.date().isoformat(),
            team=row[0] if row else None,
            inr=round(row[1], 8) if row else 0,
        )
    finally:
        db.close()


if __name__ == "__main__":
    server.run(transport="stdio")
