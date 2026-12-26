"""Interactive local launcher for the browser dashboard."""

import os
import secrets
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path


def open_dashboard():
    for _ in range(100):
        try:
            with (
                socket.create_connection(("127.0.0.1", 8080), timeout=0.3),
                socket.create_connection(("127.0.0.1", 8081), timeout=0.3),
            ):
                webbrowser.open("http://127.0.0.1:8080")
                return
        except OSError:
            time.sleep(0.2)


if __name__ == "__main__":
    os.chdir(Path(__file__).resolve().parent)
    choice = input(
        "1. Offline demo (no keys)   2. Live Gemini and Groq\nChoose 1 or 2: "
    ).strip()
    if choice not in ("1", "2"):
        sys.exit("Choose 1 or 2.")
    for port in [8080, 8081, 8082] if choice == "1" else [8080, 8081]:
        with socket.socket() as sock:
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                sys.exit(f"Port {port} in use. Stop your previous server.")
    if choice == "2":
        from start_live import configure

        configure()
    else:
        admin = secrets.token_urlsafe(18)
        os.environ.update(
            ADMIN_KEY=admin,
            DEMO="1",
            EVAL_HOOKS="0",
            HOST="127.0.0.1",
            DB="dashboard-demo.db",
        )
        print("Dashboard admin key for this session:", admin, flush=True)
    from main import serve

    threading.Thread(target=open_dashboard, daemon=True).start()
    serve()
