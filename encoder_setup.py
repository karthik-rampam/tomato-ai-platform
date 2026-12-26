"""Prepare pinned CPU model assets. No prompts or keys are sent during setup."""

import hashlib
import os
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent / "encoder"
URL = "https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/1110a243fdf4706b3f48f1d95db1a4f5529b4d41/"
FILES = {
    "tokenizer.json": "be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037",
    "onnx/model_quint8_avx2.onnx": "b941bf19f1f1283680f449fa6a7336bb5600bdcd5f84d10ddc5cd72218a0fd21",
}


def valid(file, expected):
    if not file.exists():
        return False
    with file.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest() == expected


def prepare():
    ROOT.mkdir(exist_ok=True)
    for path, expected in FILES.items():
        file = ROOT / Path(path).name
        if valid(file, expected):
            continue
        print("Downloading", path, flush=True)
        tmp = file.with_suffix(".part" + str(os.getpid()))
        try:
            with urlopen(URL + path, timeout=100) as source, tmp.open("wb") as dest:
                while block := source.read(1024 * 1024):
                    dest.write(block)
            if not valid(tmp, expected):
                raise ValueError("Encoder checksum mismatch")
            tmp.replace(file)
        finally:
            tmp.unlink(missing_ok=True)


if __name__ == "__main__":
    prepare()
    print("MiniLM files verified.")
