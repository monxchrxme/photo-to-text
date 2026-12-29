"""Явная подготовка ресурсов. Измерения никогда не вызывают download()."""

import hashlib
import json
import ssl
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

import certifi

ROOT = Path(".local")
MODELS = json.loads(Path(__file__).with_name("assets.json").read_text(encoding="utf-8"))
KAGGLE = (
    "https://api.kaggle.com/v1/datasets/download/"
    "constantinwerner/cyrillic-handwriting-dataset?datasetVersionNumber=5"
)
# Версия 5. В начале ZIP лежат test.tsv и все test/*.png, в конце — каталог ZIP.
PARTS = {
    "test.bin": (0, 51868289, "bb368a576f74703b4fb6a4ac3e28042cedae72271274c9a80b9961e0ec3925dd"),
    "index.bin": (
        1617427207,
        1623532904,
        "22005a836035a6182081a022670efa157e33f82f0945b478a088deb1979c1674",
    ),
}


def valid(path: Path, checksum: str) -> bool:
    if not path.is_file():
        return False
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == checksum


def download(url: str, dest: Path, checksum: str, span: tuple[int, int] | None = None):
    if valid(dest, checksum):
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"Загрузка {dest}", flush=True)
    request = Request(url)
    if span:
        request.add_header("Range", f"bytes={span[0]}-{span[1]}")
    for attempt in range(3):
        try:
            ctx = ssl.create_default_context(cafile=certifi.where())
            with urlopen(request, timeout=120, context=ctx) as response:
                if span and response.status != 206:
                    raise ValueError("Kaggle не вернул запрошенный фрагмент ZIP")
                with TemporaryDirectory(dir=dest.parent) as temp:
                    pending = Path(temp) / "download"
                    with pending.open("wb") as tmp:
                        while chunk := response.read(1024 * 1024):
                            tmp.write(chunk)
                    if not valid(pending, checksum):
                        raise ValueError(f"Контрольная сумма не совпала для {dest}")
                    pending.replace(dest)
            return
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2**attempt)


def prepare(name: str):
    if name == "chd":
        for filename, (start, end, digest) in PARTS.items():
            download(KAGGLE, ROOT / "chd" / filename, digest, (start, end))
        return
    spec = MODELS[name]
    for filename, digest in spec["files"].items():
        url = f"https://huggingface.co/{spec['repo']}/resolve/{spec['revision']}/{filename}"
        download(url, ROOT / "models" / name / filename, digest)


def check(name: str) -> Path:
    if name == "chd":
        folder = ROOT / name
        hashes = {k: v[2] for k, v in PARTS.items()}
    else:
        folder = ROOT / "models" / name
        hashes = MODELS[name]["files"]
    for filename, checksum in hashes.items():
        if not valid(folder / filename, checksum):
            raise ValueError(f"Ресурс отсутствует или повреждён. Выполните photo-text fetch {name}")
    return folder
