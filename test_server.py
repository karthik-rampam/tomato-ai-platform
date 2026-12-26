import os
import socket
import subprocess
import sys
from contextlib import contextmanager


@contextmanager
def test_server(**settings):
    for port in (8080, 8081, 8082):
        with socket.socket() as sock:
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                raise SystemExit(
                    f"Port {port} in use. Stop the running Tomato server before testing."
                )
    proc = subprocess.Popen(
        [sys.executable, "main.py"], env=dict(os.environ, **settings)
    )
    try:
        yield
    finally:
        if proc.poll() is None:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"], check=True
                )
            else:
                proc.terminate()
        proc.wait(10)
