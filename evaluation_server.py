"""Local live evaluation only. Use the normal launcher for everyday use."""

import os

from start_live import configure

if __name__ == "__main__":
    configure()
    os.environ["EVAL_HOOKS"] = "1"
    print(
        "Local evaluation mode. New team creation is open. Stop with Ctrl+C when done."
    )
    from main import serve

    serve()
