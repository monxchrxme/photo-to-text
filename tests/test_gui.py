import os
from time import monotonic

import pytest
from PIL import Image

os.environ["QT_QPA_PLATFORM"] = "offscreen"
pytest.importorskip("PySide6")

from docx import Document
from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox

from photo_to_text.data import sheets
from photo_to_text.dialogs import ExportDialog
from photo_to_text.gui import Window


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
    deadline = monotonic() + 10
    while w.job is not None and monotonic() < deadline:
        QTest.qWait(20)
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
