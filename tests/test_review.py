import pytest
from PIL import Image, UnidentifiedImageError

from photo_to_text.data import sheets
from photo_to_text.review import Row, character_hint, detect, highlight, open_photo


def test_corrections_and_confirmations_survive_late_answers():
    row = Row((0, 0, 200, 40))
    row.receive("v5", "A")
    assert row.text == "A"
    row.edit("А")
    row.receive("vl", "B")
    assert row.text == "А" and row.answers["vl"] == "B"
    row.move((0, 5, 205, 50))
    assert row.text == "А" and not row.answers
    row.edit("")
    row.receive("v5", "late")
    assert row.text == ""
    row = Row((1, 1, 25, 20))
    row.receive("v5", "first")
    row.checked = True
    row.receive("vl", "second")
    assert row.text == "first"
    row.edit("change")
    assert not row.checked


def test_diff_is_not_markup():
    marked = highlight("0", '<img src="https://example.test/">&')
    assert "<img" not in marked
    assert "&lt;img" in marked
    assert "∅" in highlight("I1", "I")
    assert "·" in highlight("x", "x ")
    assert "background-color" in highlight("А", "A")
    assert "U+0410" in character_hint("😀АA", 2)
    assert "латиница" in character_hint("😀АA", 3)


def test_detect_at_source_resolution():
    for sheet in sheets(6, 42):
        boxes = detect(sheet.image)
        assert len(boxes) == 6
        large = sheet.image.resize((sheet.image.width * 3, sheet.image.height * 3))
        scaled = detect(large)
        assert len(scaled) == 6
        assert scaled[-1][1] > large.height * 0.7
    assert detect(Image.new("RGB", (640, 300), "white")) == []


def test_photo_orientation_formats_and_alpha(tmp_path):
    pytest.importorskip("pillow_heif")
    source = Image.new("RGB", (72, 36), "white")
    exif = Image.Exif()
    exif[274] = 6
    photo = tmp_path / "test.jpg"
    source.save(photo, exif=exif)
    assert open_photo(photo).size == (36, 72)
    assert not open_photo(photo).info
    im = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    im.save(tmp_path / "alpha.png")
    assert open_photo(tmp_path / "alpha.png").getpixel((0, 0)) == (255, 255, 255)
    source.save(tmp_path / "demo.heic", format="HEIF")
    assert open_photo(tmp_path / "demo.heic").size == source.size
    photo.write_bytes(b"bad")
    with pytest.raises(UnidentifiedImageError):
        open_photo(photo)
