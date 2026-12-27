"""Check public demo boundaries offline. No database, keys or provider required."""
import asyncio
from types import SimpleNamespace
from unittest.mock import patch

from aiohttp import web
import control
from core import errors


async def request(path, method="GET"):
    req = SimpleNamespace(path=path, method=method, headers={})
    try:
        return await errors(req, control.api)
    except web.HTTPException as exc:
        return exc


async def check():
    with patch.dict("os.environ", ADMIN_KEY="offline-test-only"):
        assert 'href="/demo"' in (await request("/")).text
        for enabled in (True, False):
            with patch.object(control, "hooks", enabled):
                demo = await request("/demo")
                assert demo.status == 200 and "Sample data" in demo.text
                assert "offline-test-only" not in demo.text
                assert "default-src 'none'" in demo.text
                assert not any(t in demo.text.lower() for t in ("<script", "<form", "<input", "<iframe"))
                assert (await request("/demo", "HEAD")).status == 200
                assert (await request("/demo", "POST")).status == 405
                assert (await request("/admin")).status == 401
                assert (await request("/admin/team", "POST")).status == 401
                assert (await request("/api/eval/providers")).status == (200 if enabled else 401)
    print("PASS read-only demo and admin boundary")


if __name__ == "__main__":
    asyncio.run(check())
