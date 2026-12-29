import hashlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from photo_to_text import assets, cli
from photo_to_text.data import handwritten


def test_assets_are_pinned_to_commits_and_no_remote_code():
    for spec in assets.MODELS.values():
        assert len(bytes.fromhex(spec["revision"])) == 20
        for filename, digest in spec["files"].items():
            assert Path(filename).suffix in {
                ".onnx",
                ".safetensors",
                ".json",
                ".jinja",
                ".txt",
                ".yml",
            }
            assert len(bytes.fromhex(digest)) == 32


def test_atomic_checksum_and_cached_download(tmp_path, monkeypatch):
    dest = tmp_path / "weights"
    dest.write_bytes(b"old")
    sha = hashlib.sha256(b"ok").hexdigest()

    def fake(*args, **kwargs):
        return io.BytesIO(b"wrong")

    monkeypatch.setattr(assets, "urlopen", fake)
    with pytest.raises(ValueError, match="сумма"):
        assets.download("https://example.test/x", dest, sha)
    assert list(tmp_path.iterdir()) == [dest]
    assert dest.read_bytes() == b"old"
    monkeypatch.setattr(assets, "urlopen", lambda *a, **k: io.BytesIO(b"ok"))
    assets.download("https://example.test/x", dest, sha)
    monkeypatch.setattr(assets, "urlopen", lambda *a, **k: pytest.fail("Повторная загрузка"))
    assets.download("https://example.test/x", dest, sha)
    assert dest.read_bytes() == b"ok"


def test_missing_model_never_fetches(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(assets, "urlopen", lambda *a, **k: pytest.fail("Сеть"))
    with pytest.raises(ValueError, match="fetch v5"):
        cli.load_reader("v5")


@pytest.mark.parametrize("args", [["--size", "0"], ["--name", "../file"], ["--models", "unknown"]])
def test_bad_flags(args):
    with pytest.raises(SystemExit):
        cli.parser().parse_args(["bench", *args])


def test_duplicate_models():
    with pytest.raises(ValueError, match="дважды"):
        cli.benchmark(cli.parser().parse_args(["bench", "--models", "v5", "v5"]))


@pytest.mark.parametrize("suite", ["synth", "marks"])
def test_cli_report_does_not_store_strings(monkeypatch, tmp_path, capsys, suite):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "load_reader", lambda name: lambda im: "demo_output")
    monkeypatch.setattr(
        sys,
        "argv",
        ["photo-text", "bench", "--suite", suite, "--size", "2", "--preprocess", "both"],
    )
    cli.main()
    path = tmp_path / ".local/runs/latest.json"
    report = json.loads(path.read_text())
    assert set(report["results"]) == {"raw", "flat"}
    if suite == "marks":
        for groups in report["results"].values():
            assert set(groups) == {
                f"{mode}/{variant}/page"
                for mode in ("clean", "photo")
                for variant in ("base", "marked", "filtered")
            }
            assert all("count_matched" in info for info in groups.values())
    for text in [capsys.readouterr().out, path.read_text(), path.with_suffix(".md").read_text()]:
        assert "demo_output" not in text
        assert "mail.test" not in text


def test_git_excludes_local_data_and_unexpected_files(tmp_path):
    root = Path(__file__).resolve().parents[1]
    (tmp_path / ".gitignore").write_bytes((root / ".gitignore").read_bytes())
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    blocked = [
        ".local/chd/test.bin",
        ".env",
        "weights.onnx",
        "1.heic",
        "scan.pdf",
        "out.csv",
        "secrets.kdbx",
        "src/photo_to_text/cache/raw.txt",
        "tests/data.png",
        "random.py",
        ".venv/bin/python",
        "docs/unsafe.md",
        "docs/marks-personal.png",
        ".cache/audit/preview.png",
        "private.docx",
        "Сверка.ptts",
        "docs/project.ptts",
        "src/photo_to_text/project.ptts",
        "Photo to Text.command",
        "result.json",
        "private/README.md",
    ]
    allowed = [
        "src/photo_to_text/data.py",
        "tests/test_data.py",
        "README.md",
        "Photo-to-Text.command",
        "uv.lock",
        "src/photo_to_text/assets.json",
        "docs/benchmark.md",
        "docs/results.svg",
        "docs/synthetic.png",
        "docs/marks.png",
        "docs/review.png",
    ]
    result = subprocess.run(
        ["git", "check-ignore", "-z", "--stdin"],
        cwd=tmp_path,
        input="\0".join(blocked + allowed) + "\0",
        capture_output=True,
        check=True,
        text=True,
    )
    assert result.stdout.split("\0") == [*blocked, ""]


@pytest.mark.skipif(os.getenv("OCR_INTEGRATION") != "1", reason="Требуются скачанные модели и CHD")
def test_real_onnx_and_chd():
    rows = list(handwritten(1544, 42))
    assert len(rows) == 1544
    assert all(r.expected for r in rows)
    report = cli.benchmark(cli.parser().parse_args(["bench", "--size", "2"]))
    assert all(m["n"] == 2 for m in report["results"]["raw"]["clean/login"]["scores"].values())


def test_preview_needs_no_assets(monkeypatch, tmp_path):
    from PIL import Image

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["photo-text", "preview", "--seed", "42"])
    cli.main()
    with Image.open(".local/preview.png") as preview:
        assert preview.mode == "RGB"
        assert preview.height > 800


def test_bad_seed(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["photo-text", "bench", "--seed", "-1"])
    with pytest.raises(SystemExit):
        cli.main()


def test_note_only_suite_reuses_same_crops(monkeypatch):
    from PIL import Image

    from photo_to_text.data import Sample

    note = Sample("test", "текст", (Image.new("L", (140, 45), 225),))
    monkeypatch.setattr(cli, "handwritten", lambda size, seed: iter([note] * size))
    monkeypatch.setattr(cli, "load_reader", lambda name: lambda im: "текст")

    def run(suite):
        args = cli.parser().parse_args(["bench", "--suite", suite, "--models", "v5", "--size", "7"])
        return cli.benchmark(args)["results"]["raw"]

    a, b = run("mixed"), run("notes")
    assert set(b) == {"clean/note", "photo/note"}
    for mode in b:
        assert a[mode]["scores"]["v5"]["exact"] == b[mode]["scores"]["v5"]["exact"] == 4
