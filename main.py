import asyncio
import multiprocessing as mp
import signal

import control
import gateway
import simulator
import workers
from core import demo, env, models, setup


def serve():
    if (
        not env("ADMIN_KEY")
        or not demo
        and not all(env(p.upper() + "_API_KEY") for p in models)
    ):
        raise SystemExit("Set ADMIN_KEY and both provider keys or ADMIN_KEY and DEMO=1")
    print("Tomato |", "Simulation" if demo else "Live", models, flush=True)
    print("Dashboard http://127.0.0.1:8080 | Ctrl+C to stop", flush=True)
    setup()
    q = mp.Queue(10000)
    children = [mp.Process(target=workers.trace, args=(q,), daemon=True)] + [
        mp.Process(target=f, daemon=True)
        for f in [control.run, workers.eval_worker] + ([simulator.run] if demo else [])
    ]
    for child in children:
        child.start()
    signal.signal(signal.SIGTERM, lambda *_: exit())
    try:
        asyncio.run(gateway.run(q))
    except KeyboardInterrupt:
        pass
    finally:
        for child in children:
            child.terminate()


if __name__ == "__main__":
    serve()
