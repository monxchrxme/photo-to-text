import json

import pytest
from PIL import Image

from photo_to_text.data import Sample
from photo_to_text.evaluation import measure, recognize, summarize, vote
from photo_to_text.models import decode_ctc, disable_network_features


def test_ctc_repeats_blank_and_spaces():
    assert decode_ctc([0, 1, 1, 0, 1, 2, 2, 3], ["", "l", "I", " "]) == "llI "


def test_strict_codepoints_and_micro_cer():
    # Второй ответ начинается с кириллической А.
    m = measure(["T ", "A", "Bcd", "zz"], ["T", "А", "bcd", "zzz"], [1, 2, 3, 4], False)
    assert m["exact"] == 0
    assert m["cer"] == 4 / 8
    assert m["edits"] == {"delete": 1, "replace": 2, "insert": 1}
    assert m["confusions"]["U+0041→U+0410"] == 1
    assert m["p50_ms"] == 2.5


def test_no_cer_clipping():
    assert measure(["x"], ["xxxy"], [0], False)["cer"] == 3.0


def test_lost_page_and_extra_lines_count():
    m = measure(["a\nb", "c"], ["", "c\nd"], [0, 1], True)
    assert m["exact"] == 0
    assert m["lines"] == 4 and m["line_hits"] == 1
    assert recognize(lambda im: "text", Sample("clean/page", "a", ()), "raw")[0] == ""


@pytest.mark.parametrize(
    ("answers", "expected"),
    [(("Q", "Z", "Z"), "Z"), (("Q", "Z", "Y"), "Q"), (("Q", "Z", "Y", "Z"), "Q")],
)
def test_majority_or_first(answers, expected):
    assert vote(answers) == expected


def test_agreement_may_be_wrong_and_report_is_aggregated():
    s = Sample("test", "Example-Only", (Image.new("L", (9, 9)),))
    results = summarize([s], {k: [("Example-0nly", 1)] for k in ("a", "b", "c")})
    assert results["test"]["agreement"] == {"unanimous": 1, "wrong": 1}
    assert results["test"]["scores"]["vote"]["p50_ms"] == 3
    assert "Example" not in json.dumps(results)


def test_offline_settings(monkeypatch):
    import os

    for key in ("HF_HUB_OFFLINE", "HF_HUB_DISABLE_TELEMETRY", "ORT_DISABLE_TELEMETRY"):
        monkeypatch.setenv(key, "0")
    disable_network_features()
    assert os.environ["ORT_DISABLE_TELEMETRY"] == os.environ["HF_HUB_OFFLINE"] == "1"
    assert os.environ["HF_HUB_DISABLE_TELEMETRY"] == "1"
