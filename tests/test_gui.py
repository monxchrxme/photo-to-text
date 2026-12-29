import os

import pytest
from PIL import Image, ImageChops

os.environ["QT_QPA_PLATFORM"] = "offscreen"
pytest.importorskip("PySide6")

from docx import Document
from PySide6.QtCore import QEventLoop, QPointF, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox

from photo_to_text.data import sheets
from photo_to_text.dialogs import ExportDialog
from photo_to_text.gui import Window
from photo_to_text.mark_dialog import MarksDialog
from photo_to_text.marks import Mark
from photo_to_text.review import NAMES


@pytest.fixture
def window(monkeypatch):
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    monkeypatch.setattr(
        "photo_to_text.worker.load_reader", lambda name: lambda im: name + " Номер 0"
    )
    w = Window()
    w.selected = ["v5", "v6"]
    w.show()
    app.processEvents()
    yield w
    w.dirty = False
    w.close()
    assert w.thread.wait(4000)
    app.processEvents()


def wait_for_ocr(w):
    if w.job is None:
        return
    loop = QEventLoop()
    timer = QTimer(loop)
    timer.timeout.connect(lambda: loop.quit() if w.job is None else None)
    timer.start(10)
    deadline = QTimer(loop)
    deadline.timeout.connect(loop.quit)
    deadline.start(10_000)
    loop.exec()
    assert w.job is None


def test_open_compare_edit_navigate_export(window, tmp_path, monkeypatch):
    w = window
    photo = tmp_path / "test.png"
    next(sheets(6, 42)).image.save(photo)
    w.open(photo)
    wait_for_ocr(w)
    assert len(w.rows) == 6 and w.current.answers.keys() == {"v5", "v6"}
    chosen = next(k for k in w.selected if w.current.answers[k] != w.current.text)
    w.variants[chosen][2].click()
    assert w.current.text == w.current.answers[chosen]
    w.editor.setPlainText("1. Уточнение  0O<> &")
    w.accept.click()
    assert w.index == 1 and w.rows[0].checked
    area = w.canvas.rectangles[0]
    QTest.mouseClick(
        w.canvas.viewport(), Qt.MouseButton.LeftButton, pos=w.canvas.mapFromScene(area.center())
    )
    assert w.index == 0 and w.editor.toPlainText() == "1. Уточнение  0O<> &"
    w.editor.insertPlainText("✓ ")
    assert not w.current.checked
    expected = [row.text for row in w.rows]

    def preview(dlg):
        assert dlg.lines == expected
        assert dlg.protect.isChecked()
        assert not dlg.submit.isEnabled()
        dlg.password.setText("test")
        dlg.repeat.setText("other")
        assert not dlg.submit.isEnabled()
        dlg.repeat.setText("test")
        assert dlg.submit.isEnabled()
        dlg.protect.setChecked(False)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ExportDialog, "exec", preview)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(tmp_path / "out"), ""))
    w.save.click()
    assert [p.text for p in Document(tmp_path / "out.docx").paragraphs] == expected
    assert not w.dirty
    w.clear()
    assert not w.rows and not w.editor.toPlainText() and w.image is None


def test_manual_selection_resize_remove(window, monkeypatch):
    w = window
    w.selected = []
    w.install(Image.new("RGB", (800, 400), "white"))
    QApplication.processEvents()
    assert not w.rows and w.canvas.drawing
    viewport = w.canvas.viewport()
    a = w.canvas.mapFromScene(QPointF(40, 40))
    b = w.canvas.mapFromScene(QPointF(300, 90))
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=a)
    QTest.mouseMove(viewport, b)
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=b)
    assert len(w.rows) == 1 and not w.canvas.drawing
    w.editor.setPlainText("Ручная запись")
    w.adjust.click()
    w.apply_box((2, 6, 400, 100))
    assert w.current.text == "Ручная запись"
    assert w.current.box == (2, 6, 400, 100)
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
    w.remove.click()
    assert not w.rows
    w.rotate()
    assert w.image.size == (400, 800)


def test_late_answer_discard_and_cancel(window, monkeypatch):
    w = window
    w.example()
    previous = w.job
    w.cancel()
    assert previous.stopped.is_set()
    w.receive(previous, w.current, "v5", "old")
    assert not w.current.answers
    w.run_missing()
    w.editor.setPlainText("Проверено вручную")
    wait_for_ocr(w)
    assert w.current.text == "Проверено вручную"
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.No)
    w.clear()
    assert w.current.text == "Проверено вручную"


def test_failed_model_does_not_block_others(window, monkeypatch, capsys):
    def load(name):
        if name == "v5":
            raise RuntimeError("sensitive-placeholder")
        return lambda im: "demo"

    monkeypatch.setattr("photo_to_text.worker.load_reader", load)
    window.example()
    wait_for_ocr(window)
    assert window.current.errors == {"v5"} and window.current.text == "demo"
    captured = capsys.readouterr()
    assert "sensitive-placeholder" not in captured.err + captured.out


def drag(canvas, start, end):
    a = canvas.mapFromScene(QPointF(*start))
    b = canvas.mapFromScene(QPointF(*end))
    QTest.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=a)
    QTest.mouseMove(canvas.viewport(), b)
    QTest.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=b)


def test_mask_reaches_every_model_and_late_results_are_discarded(window, monkeypatch):
    calls = {name: [] for name in NAMES}
    loads = []

    def load(name):
        loads.append(name)

        def read(image):
            calls[name].append(image)
            return name

        return read

    monkeypatch.setattr("photo_to_text.worker.load_reader", load)
    w = window
    w.selected = list(NAMES)
    w.example()
    stale = w.job
    photo = w.image.copy()
    w.all_marks.click()
    assert stale.stopped.is_set()
    w.receive(stale, w.current, "v5", "obsolete")
    assert not w.current.answers
    assert w.job.image is w.page.working and w.job.image is not w.image
    wait_for_ocr(w)
    assert w.show_input.isVisible() and not w.show_input.isChecked()
    w.show_input.click()
    assert w.detail_title.text() == "Фрагмент для OCR"
    for name in NAMES:
        received = calls[name][-len(w.rows) :]
        for fragment, row in zip(received, w.rows, strict=True):
            target = w.page.working.crop(row.box)
            assert fragment.size == target.size
            assert ImageChops.difference(fragment, target).getbbox() is None
            assert row.answers[name] == name
    assert ImageChops.difference(photo, w.image).getbbox() is None
    w.all_marks.click()
    wait_for_ocr(w)
    assert w.page.working is w.image and not w.show_input.isVisible()
    assert loads == list(NAMES)


def test_dialog_selection_checkboxes_preview_and_apply(window, monkeypatch):
    w = window
    w.example()
    wait_for_ocr(w)
    keep = w.rows[-1]
    answers = keep.answers.copy()

    def choose(dlg):
        dlg.show()
        QApplication.processEvents()
        assert dlg.listing.count() == 6
        target = dlg.canvas.rectangles[0]
        QTest.mouseClick(
            dlg.canvas.viewport(),
            Qt.MouseButton.LeftButton,
            pos=dlg.canvas.mapFromScene(target.center()),
        )
        assert dlg.listing.item(0).checkState() == Qt.CheckState.Checked
        dlg.listing.item(1).setCheckState(Qt.CheckState.Checked)
        assert dlg.all_marks.checkState() == Qt.CheckState.PartiallyChecked
        assert len(dlg.state.selected) == 2
        dlg.preview.click()
        assert not dlg.canvas.rectangles and not dlg.buttons["area"].isEnabled()
        assert not w.page.exclusions.selected
        dlg.preview.click()
        assert len(dlg.canvas.rectangles) == 6
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(MarksDialog, "exec", choose)
    w.choose_marks.click()
    assert w.all_marks.checkState() == Qt.CheckState.PartiallyChecked
    assert len(w.page.exclusions.selected) == 2
    assert len(w.job.tasks) == 2 * len(w.selected)
    wait_for_ocr(w)
    assert w.rows[-1] is keep and keep.answers == answers
    w.all_marks.click()
    assert len(w.page.exclusions.selected) == 6
    wait_for_ocr(w)
    w.dirty = False
    w.clear()
    assert w.page is None
    w.example()
    assert not w.page.exclusions.selected


def test_manual_area_and_brush_without_auto_candidates(window, monkeypatch):
    w = window
    w.selected = []
    w.install(Image.new("RGB", (800, 400), "white"))
    assert not w.all_marks.isEnabled() and w.choose_marks.isEnabled()

    def choose(dlg):
        dlg.show()
        QApplication.processEvents()
        assert dlg.empty.isVisible()
        dlg.buttons["area"].click()
        drag(dlg.canvas, (160, 30), (40, 90))
        area = dlg.state.items[0]
        assert area.kind == "area" and area in dlg.state.selected
        dlg.buttons["brush"].click()
        dlg.width_box.setValue(7)
        dlg.canvas.zoom(1.25)
        drag(dlg.canvas, (250, 220), (360, 290))
        stroke = dlg.state.items[-1]
        assert stroke.kind == "brush" and len(dlg.state.selected) == 2
        x, y, _, _ = stroke.box
        assert stroke.mask.getpixel((305 - x, 255 - y)) == 255
        assert dlg.delete.isEnabled()
        dlg.delete.click()
        assert dlg.state.items == (area,)
        dlg.undo_btn.click()
        assert dlg.state.items == (area, stroke)
        dlg.all_marks.click()
        assert not dlg.state.selected
        dlg.all_marks.click()
        assert dlg.state.selected == {area, stroke}
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(MarksDialog, "exec", choose)
    w.choose_marks.click()
    assert w.all_marks.isChecked() and w.canvas.drawing
    applied = w.page.exclusions

    def cancel(dlg):
        dlg.all_marks.click()
        assert not dlg.state.selected
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(MarksDialog, "exec", cancel)
    w.choose_marks.click()
    assert w.page.exclusions is applied


def test_edited_line_survives_mask_change_and_docx_export(window, tmp_path, monkeypatch):
    w = window
    w.example()
    wait_for_ocr(w)
    value = "1. Сверено  AА/0O!  "
    w.editor.setPlainText(value)
    w.confirm()
    w.select(0)
    w.apply_exclusions(w.page.exclusions.add(Mark((20, 30, 65, 58), "area")))
    wait_for_ocr(w)
    assert w.current.text == value and w.current.manual and not w.current.checked
    assert w.editor.toPlainText() == value

    def preview(dlg):
        dlg.protect.setChecked(False)
        return QDialog.DialogCode.Accepted

    filename = tmp_path / "result.docx"
    monkeypatch.setattr(ExportDialog, "exec", preview)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(filename), ""))
    w.export()
    result = Document(filename)
    assert [p.text for p in result.paragraphs] == [r.text for r in w.rows]
    assert not result.inline_shapes


def test_filter_before_first_job_and_reset_on_next_photo(window):
    w = window
    w.exclude_at_start.click()
    w.example()
    assert w.all_marks.isChecked() and w.job.image is not w.image
    assert w.job.image is w.page.working
    wait_for_ocr(w)
    w.detail.zoom(1.25)
    zoom = w.detail.transform().m11()
    w.show_input.click()
    assert w.detail.transform().m11() == zoom
    w.clear()
    assert not w.exclude_at_start.isChecked()
    w.example()
    assert w.job.image is w.image and not w.page.exclusions.selected
