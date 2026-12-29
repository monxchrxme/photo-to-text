import json
import os
from zipfile import ZipFile

import pytest
from PIL import Image, ImageChops

from photo_to_text.annotations import annotate
from photo_to_text.data import sheets
from photo_to_text.document import Page
from photo_to_text.marks import Mark
from photo_to_text.session import Session, SessionError, ViewState, load_session, save_session


def test_complete_session_roundtrip_without_segmentation(tmp_path, monkeypatch):
    photo = annotate(next(sheets(6, 42)), 42)
    photo = photo.resize((photo.width * 2, photo.height * 2))
    photo.info["exif"] = b"private-camera-information"
    page = Page(photo)
    ring = page.exclusions.items[3]
    assert ring.mask.width < ring.box[2] - ring.box[0]
    brush = Mark.brush([(12, 4), (90, 14), (44, 2)], 5, photo.size)
    area = Mark((50, 20, 70, 32), "area")
    page.apply(page.exclusions.toggle(ring).add(brush).add(area).toggle(area))
    first, second, third, fourth, fifth, last = page.rows
    first.receive("v5", "Вариант")
    first.receive("v6", "")
    first.receive("vl", None)
    first.edit("1.  Latin A и А\t<>&!  \n🙂  ")
    first.checked = True
    second.receive("apple", "Ответ скрытой модели")
    third.edit("")
    fourth.receive("v5", "Черновик")
    fourth.checked = True
    page.remove(fifth)
    page.set_box((22, last.box[1], 510, last.box[3]), last)
    another = page.set_box((522, last.box[1], 640, last.box[3]))
    another.edit("Новая рамка")
    view = ViewState(
        selection=(2, 5), photo=(1.75, 120, 310), detail=(4.5, 1, 2), show_input=True, folded=True
    )
    saved = Session(page, 0, ("v5", "vl", "v6"), view)
    out = tmp_path / "Работа.ptts"
    save_session(out, saved)
    assert list(tmp_path.iterdir()) == [out]
    if os.name == "posix":
        assert out.stat().st_mode & 0o777 == 0o600
    with ZipFile(out) as archive:
        assert archive.testzip() is None
        assert b"private-camera-information" not in archive.read("original.png")
        assert str(tmp_path).encode() not in archive.read("session.json")
    with monkeypatch.context() as patch:
        for fn in ("detect", "find_marks"):
            patch.setattr("photo_to_text.document." + fn, lambda *a: pytest.fail("Повторный поиск"))
        restored = load_session(out)
    assert (restored.index, restored.models, restored.view) == (0, saved.models, view)
    loaded = restored.page
    assert not ImageChops.difference(photo, loaded.original).getbbox()
    assert not ImageChops.difference(page.working, loaded.working).getbbox()
    assert [vars(row) for row in loaded.rows] == [vars(row) for row in page.rows]
    assert loaded.removed == page.removed
    for old, new in zip(page.exclusions.items, loaded.exclusions.items, strict=True):
        assert (new.box, new.kind, new.mask) == (old.box, old.kind, old.mask)
        assert (new in loaded.exclusions.selected) == (old in page.exclusions.selected)
    loaded.apply(loaded.exclusions.all(False))
    assert loaded.working is loaded.original
    assert fifth.box not in [row.box for row in loaded.rows]
    assert loaded.rows[0].text == first.text and loaded.rows[0].checked
    assert loaded.rows[-1].fixed and loaded.rows[-1].text == another.text


def test_no_rows_and_no_models_are_preserved(tmp_path):
    page = Page(next(sheets(6, 42)).image)
    for row in page.rows.copy():
        page.remove(row)
    path = tmp_path / "empty.PTTS"
    save_session(path, Session(page, -1, ()))
    restored = load_session(path)
    assert not restored.page.rows and restored.index == -1 and not restored.models
    assert restored.page.original.mode == "L"
    restored.page.apply(restored.page.exclusions.add(Mark((5, 5, 35, 18), "area")))
    assert not restored.page.rows


def sample():
    page = Page(Image.new("RGB", (240, 160), "white"))
    page.apply(page.exclusions.add(Mark.brush([(2, 3), (10, 4)], 5, (240, 160))))
    page.set_box((10, 10, 128, 40)).edit("Вымышленное значение")
    return Session(page, 0, ("v5",))


@pytest.mark.parametrize(
    "change",
    [
        lambda data: data.update(version=99),
        lambda data: data.update(index=3),
        lambda data: data.update(models=["v6-ru", "v6-ru"]),
        lambda data: data.update(models=["unknown"]),
        lambda data: data["rows"][0].update(box=[0, 0, 241, 161]),
        lambda data: data["rows"][0].update(checked="да"),
        lambda data: data["rows"][0].update(answers={"v5": [1]}),
        lambda data: data["rows"][0].update(text="\ud800"),
        lambda data: data["marks"][0].update(kind="unknown"),
        lambda data: data["marks"][0].update(box=[10, 10, 11, 11]),
        lambda data: data["view"].update(photo=[float("nan"), 0, 0]),
        lambda data: data.update(removed=[[0, 0, 1, 0]]),
    ],
)
def test_invalid_manifest_is_rejected(tmp_path, change):
    out = tmp_path / "test.ptts"
    save_session(out, sample())
    with ZipFile(out) as archive:
        files = {key: archive.read(key) for key in archive.namelist()}
    data = json.loads(files.pop("session.json"))
    change(data)
    with ZipFile(out, "w") as archive:
        archive.writestr("session.json", json.dumps(data))
        for name, value in files.items():
            archive.writestr(name, value)
    with pytest.raises(SessionError) as error:
        load_session(out)
    assert "Вымышленное значение" not in str(error.value)


def test_broken_file_and_missing_mask(tmp_path):
    out = tmp_path / "test.ptts"
    out.write_bytes(b"not an archive")
    with pytest.raises(SessionError):
        load_session(out)
    save_session(out, sample())
    with ZipFile(out) as archive:
        original, metadata = archive.read("original.png"), archive.read("session.json")
    with ZipFile(out, "w") as archive:
        archive.writestr("session.json", metadata)
        archive.writestr("original.png", original)
    with pytest.raises(SessionError):
        load_session(out)


def test_archive_rejects_unexpected_entries_and_oversized_input(tmp_path, monkeypatch):
    out = tmp_path / "test.ptts"
    save_session(out, sample())
    with monkeypatch.context() as patch:
        patch.setattr("photo_to_text.session.MAX_FILE", out.stat().st_size - 1)
        with pytest.raises(SessionError):
            load_session(out)
    with monkeypatch.context() as patch:
        patch.setattr("photo_to_text.session.MAX_JSON", 4)
        with pytest.raises(SessionError):
            load_session(out)
    with ZipFile(out, "a") as archive:
        archive.writestr("unexpected.txt", b"unrelated file")
    with pytest.raises(SessionError):
        load_session(out)
    assert list(tmp_path.iterdir()) == [out]


def test_failed_write_keeps_previous_file(tmp_path, monkeypatch):
    out = tmp_path / "test.ptts"
    session = sample()
    save_session(out, session)
    original = out.read_bytes()
    session.page.rows[0].edit("Более поздняя правка")

    def fail(*args):
        raise OSError("Искусственная ошибка записи")

    for target in ("photo_to_text.session._write_png", "photo_to_text.storage.os.replace"):
        with monkeypatch.context() as patch:
            patch.setattr(target, fail)
            with pytest.raises(OSError):
                save_session(out, session)
        assert out.read_bytes() == original and list(tmp_path.iterdir()) == [out]
    with pytest.raises(SessionError):
        save_session(out.with_suffix(".docx"), session)
