"""Conservative team-local vector cache for single-turn English questions."""

import asyncio
import re
import time
from concurrent.futures import ThreadPoolExecutor

from encoder_setup import FILES, ROOT, valid

pool = ThreadPoolExecutor(max_workers=1)
cache = {}
session = None


def load():
    global session, tokenizer
    import onnxruntime as ort
    from tokenizers import Tokenizer

    for path, checksum in FILES.items():
        if not valid(ROOT / path.split("/")[-1], checksum):
            raise RuntimeError("Run python encoder_setup.py first")
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2
    opts.inter_op_num_threads = 1
    tokenizer = Tokenizer.from_file(str(ROOT / "tokenizer.json"))
    tokenizer.no_truncation()
    session = ort.InferenceSession(
        str(ROOT / "model_quint8_avx2.onnx"),
        sess_options=opts,
        providers=["CPUExecutionProvider"],
    )


def vector(s):
    import numpy as np

    if session is None:
        load()
    ids = np.array([tokenizer.encode(s).ids], dtype=np.int64)
    if ids.shape[1] > 128:
        return None
    feed = {
        "input_ids": ids,
        "attention_mask": np.ones_like(ids),
        "token_type_ids": np.zeros_like(ids),
    }
    out = session.run(None, {i.name: feed[i.name] for i in session.get_inputs()})[0][
        0
    ].mean(axis=0)
    return out / max(float(np.linalg.norm(out)), 1e-9)


def signature(s):
    text = s.casefold()
    if not re.fullmatch(r"[a-z ,?!.']+", text) or re.search(
        r"\b(no|not|never|without|except|avoid|free|yesterday|tomorrow|today|mine|me|i|our|we|your|his|her|their|before|after|under|over|increase|decrease|enable|disable|from|to|versus|vs|or|and)\b|n't",
        text,
    ):
        return ("literal", s)
    phrase = text.strip(" ?!.")
    if phrase in ("delivery fee", "shipping price", "shipping cost", "delivery price"):
        return ("delivery-cost",)
    # Permit paraphrases that preserve concrete content terms. Reject changed entities.
    terms = re.findall("[a-z]+", text)
    filler = set(
        "a an the what is are please explain describe define can could you how does do work tell about meaning of this that in simple words terms briefly".split()
    )
    anchors = tuple(w for w in terms if w not in filler)
    return ("topic", anchors) if anchors else ("literal", s)


async def lookup(scope, s, c, t):
    scope = (scope, signature(s))
    if len(cache) >= 1024 and scope not in cache:
        cache.pop(next(iter(cache)))
    normalized = (
        re.sub("shipping", "delivery", s, flags=re.I)
        if scope[-1] == ("delivery-cost",)
        else s
    )
    v = await asyncio.get_running_loop().run_in_executor(pool, vector, normalized)
    if v is None:
        return None, None
    now = time.monotonic()
    items = cache.setdefault(scope, [])
    items[:] = [x for x in items if x[0] > now][-63:]
    best = -1
    hit = None
    for _, u, text, a in reversed(items):
        score = 1.0 if text == s else min(0.999999, float(u @ v))
        if score > best:
            best, hit = score, a
    if hit is not None:
        t["similarity"] = round(best, 5)
        if best >= c["threshold"]:
            t["saved_tokens"] = hit["usage"]["total_tokens"]
            return hit, None
    return None, lambda a: items.append((time.monotonic() + c["ttl"], v, s, a))
