"""Local interactive startup. Provider credentials are never written to disk."""

import getpass
import os
import secrets
import socket
import sys
from pathlib import Path


def configure():
    os.chdir(Path(__file__).resolve().parent)
    for port in (8080, 8081):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                sys.exit(f"Port {port} is busy. Stop the other server first.")
    print(
        "Use free-tier projects only if you want to avoid billing. Key entry is hidden."
    )
    for provider in ("GEMINI", "GROQ"):
        key = getpass.getpass(f"Paste {provider} API key and press Enter: ").strip()
        if not key or not key.isascii() or any(c.isspace() for c in key):
            sys.exit("Missing or malformed key. Run start_live.py again.")
        os.environ[provider + "_API_KEY"] = key
    admin = secrets.token_urlsafe(18)
    os.environ.update(
        ADMIN_KEY=admin, DEMO="0", EVAL_HOOKS="0", HOST="127.0.0.1", TIMEOUT="30"
    )
    print("Dashboard admin key for this session:", admin, flush=True)


if __name__ == "__main__":
    configure()
    from main import serve

    serve()
