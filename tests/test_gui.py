import os

import pytest
from PIL import Image, ImageChops

os.environ["QT_QPA_PLATFORM"] = "offscreen"
pytest.importorskip("PySide6")

from docx import Document
from PySide6.QtCore import QEventLoop, QPoint, QPointF, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox

from photo_to_text.data import sheets
from photo_to_text.dialogs import ExportDialog
from photo_to_text.gui import Window
from photo_to_text.mark_dialog import MarksDialog
from photo_to_text.marks import Mark
from photo_to_text.review import NAMES, Row
from photo_to_text.session import load_session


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
        assert dlg.lines == document_lines(w) == expected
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
    assert (
        [p.text for p in Document(tmp_path / "out.docx").paragraphs]
        == document_lines(w)
        == expected
    )
    # DOCX не хранит прогресс сверки. Закрытие всё ещё предлагает сохранить его.
    assert w.dirty
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Discard)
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
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Discard)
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
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Cancel)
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


def document_lines(w):
    model = w.document.model()
    return [model.index(i, 0).data() for i in range(model.rowCount())]


def test_document_tracks_drafts_checks_and_navigation(window):
    w = window
    w.example()
    wait_for_ocr(w)
    assert document_lines(w) == [r.text for r in w.rows]
    assert w.document.currentIndex().row() == 0
    value = "1.  Два пробела  <b>& АA/0О\nПродолжение"
    w.editor.setPlainText(value)
    assert document_lines(w)[0] == value
    w.accept.click()
    assert w.document.currentIndex().row() == 1 and w.index == 1
    assert "Абзац 1 проверен" in w.help.text()
    first = w.document.model().index(0, 0)
    assert first.data(Qt.ItemDataRole.UserRole)
    QApplication.processEvents()
    QTest.mouseClick(
        w.document.viewport(), Qt.MouseButton.LeftButton, pos=w.document.visualRect(first).center()
    )
    assert w.index == 0 and w.editor.toPlainText() == value
    QTest.mouseDClick(
        w.document.viewport(), Qt.MouseButton.LeftButton, pos=w.document.visualRect(first).center()
    )
    assert w.editor.hasFocus()
    assert w.accept.text() == "К следующей непроверенной"
    w.accept.click()
    assert w.index == 1 and len(document_lines(w)) == 6
    for _ in range(5):
        w.accept.click()
    assert w.meter.value() == 6 and not w.accept.isEnabled()
    w.editor.insertPlainText("Правка ")
    assert not w.current.checked and w.accept.isEnabled()
    assert "Все строки проверены" not in w.status.text()
    assert not w.document.currentIndex().data(Qt.ItemDataRole.UserRole)
    w.dirty = False
    w.clear()
    assert document_lines(w) == [] and not w.document.currentIndex().isValid()


def test_add_reframe_remove_in_document_order(window, monkeypatch):
    w = window
    w.selected = []
    w.install(Image.new("RGB", (800, 400), "white"))
    assert not w.right_panes.widget(1).isVisible()
    w.apply_box((5, 125, 680, 168))
    assert document_lines(w) == [""] and "Добавлен абзац 1" in w.help.text()
    w.editor.setPlainText("Первый")
    w.confirm()
    w.add.click()
    w.apply_box((5, 20, 670, 60))
    assert document_lines(w) == ["", "Первый"]
    assert "Добавлен абзац 1 из 2" in w.help.text()
    w.editor.setPlainText("Новый")
    w.adjust.click()
    w.apply_box((10, 250, 650, 300))
    assert document_lines(w) == ["Первый", "Новый"]
    assert w.document.currentIndex().row() == 1
    assert "с позиции 1 на 2" in w.help.text()
    w.adjust.click()
    w.apply_box((10, 250, 660, 310))
    assert "место" in w.help.text() and document_lines(w) == ["Первый", "Новый"]
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
    w.remove.click()
    assert document_lines(w) == ["Первый"]
    assert w.document.currentIndex().row() == 0


def move_handle(panes, index, dx, dy):
    handle = panes.handle(index)
    center = handle.rect().center()
    QTest.mousePress(handle, Qt.MouseButton.LeftButton, pos=center)
    QTest.mouseMove(handle, center + QPoint(dx, dy))
    QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, pos=center)
    QApplication.processEvents()


def test_resizing_and_expanding_preserve_the_editor_and_previous_layout(window):
    w = window
    w.example()
    wait_for_ocr(w)
    QApplication.processEvents()
    initial = w.right_panes.sizes()
    left_width = w.canvas.width()
    move_handle(w.columns, 1, -50, 0)
    assert w.canvas.width() < left_width
    detail = w.detail.height()
    move_handle(w.right_panes, 1, 0, 20)
    assert w.detail.height() > detail
    height = w.editor.height()
    move_handle(w.right_panes, 2, 0, -70)
    assert w.editor.height() > height
    previous = w.right_panes.sizes()
    w.editor.setPlainText("Первая строка\nВторая строка")
    w.editor.insertPlainText("!")
    pos = w.editor.textCursor().position()
    w.expand.click()
    QApplication.processEvents()
    assert not w.detail.isVisible() and w.editor.height() > sum(previous) * 0.8
    assert w.editor.textCursor().position() == pos
    QTest.keyClick(w.editor, Qt.Key.Key_Escape)
    QApplication.processEvents()
    assert w.detail.isVisible() and w.right_panes.sizes() == previous
    w.editor.undo()
    assert w.current.text == "Первая строка\nВторая строка"
    QTest.mouseDClick(w.right_panes.handle(2), Qt.MouseButton.LeftButton)
    QApplication.processEvents()
    assert w.right_panes.sizes() == initial
    photo_height = w.canvas.height()
    move_handle(w.left_panes, 1, 0, 35)
    assert w.canvas.height() > photo_height
    previous = w.left_panes.sizes()
    w.toggle_document.click()
    QApplication.processEvents()
    assert not w.document.isVisible() and w.canvas.height() > photo_height + 35
    w.step(1)
    w.toggle_document.click()
    QApplication.processEvents()
    assert w.left_panes.sizes() == previous
    assert w.document.isVisible() and w.document.currentIndex().row() == 1


def test_document_keeps_current_paragraph_visible_without_stealing_manual_scroll(window):
    w = window
    w.selected = []
    w.install(Image.new("RGB", (800, 1300), "white"))
    w.rows.extend(Row((20, i * 40, 780, i * 40 + 35)) for i in range(30))
    w.select(20)
    doc = w.document

    def in_view():
        QTest.qWait(20)
        return doc.visualRect(doc.currentIndex()).intersects(doc.viewport().rect())

    assert in_view()
    for row in w.rows:
        row.edit("xyЖ_" * 42)
        doc.refresh(row)
    assert in_view()
    w.resize(940, 650)
    assert in_view()
    assert doc.visualRect(doc.currentIndex()).height() > 30
    doc.verticalScrollBar().setValue(0)
    assert not in_view()
    w.rows[0].edit("Новое значение")
    doc.refresh(w.rows[0])
    assert not in_view() and doc.verticalScrollBar().value() == 0


def test_reopen_after_restart_with_editor_selection_and_view(window, tmp_path, monkeypatch):
    w = window
    w.exclude_at_start.click()
    w.example()
    wait_for_ocr(w)
    w.editor.setPlainText("1. Подтверждённая строка")
    w.confirm()
    w.select(3)
    w.editor.setPlainText("4. Ручная правка 🙂 mixed\n  Две строки")
    w.show_input.click()
    move_handle(w.columns, 1, -35, 0)
    move_handle(w.left_panes, 1, 0, 25)
    move_handle(w.right_panes, 2, 0, -30)
    w.canvas.zoom(2.5)
    w.detail.zoom(1.5)
    w.canvas.centerOn(404, 242)
    cursor = w.editor.textCursor()
    cursor.setPosition(25)
    cursor.setPosition(3, cursor.MoveMode.KeepAnchor)
    w.editor.setTextCursor(cursor)
    w.toggle_document.click()
    w.expand.click()
    QApplication.processEvents()
    previous = w.view_state()
    lines = document_lines(w)
    file = tmp_path / "Пример.ptts"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(file.with_suffix("")), ""))
    w.save_session_btn.click()
    assert file.exists() and not w.dirty and w.session_path == file
    w.clear()
    assert w.session_path is None and not w.save_session_btn.isVisible()
    assert file.name not in w.windowTitle()
    loads = []
    monkeypatch.setattr("photo_to_text.worker.load_reader", lambda name: loads.append(name))
    monkeypatch.setattr("photo_to_text.gui.unavailable", lambda name: "Нет весов")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(file), ""))
    restored = Window()
    restored.show()
    try:
        assert restored.open_session_btn.isVisible()
        restored.open_session_btn.click()
        QTest.qWait(20)
        assert restored.session_path == file
        assert restored.selected == ["v5", "v6"] and not loads and not restored.job
        assert not restored.retry.isVisible() and not restored.dirty
        assert restored.index == 3 and restored.document.currentIndex().row() == 3
        assert restored.current.manual and restored.rows[0].checked
        assert restored.editor.toPlainText() == lines[3] and document_lines(restored) == lines
        assert restored.meter.value() == 1 and restored.all_marks.isChecked()
        assert restored.detail_title.text() == "Фрагмент для OCR"
        assert restored.expand.isChecked() and restored.toggle_document.isChecked()
        view = restored.view_state()
        assert view.selection == previous.selection and view.show_input
        assert view.columns == previous.columns and view.left == previous.left
        assert view.right == previous.right
        assert view.photo == previous.photo
        assert view.detail == previous.detail
        restored.expand.click()
        restored.toggle_document.click()
        QApplication.processEvents()
        assert restored.left_panes.sizes() == list(previous.left)
        assert restored.right_panes.sizes() == list(previous.right)
        restored.editor.insertPlainText("Изменено")
        assert restored.dirty and restored.save_session()
        assert load_session(file).page.rows[3].text == restored.current.text
    finally:
        restored.dirty = False
        restored.close()
        assert restored.thread.wait(4000)


def test_partial_session_resumes_only_missing_answers_on_request(window, tmp_path, monkeypatch):
    w = window
    w.example()
    stale = w.job
    w.receive(stale, w.current, "v5", "Сохранённый ответ")
    w.receive(stale, w.current, "v6", "")
    w.editor.setPlainText("Правка до конца OCR")
    out = tmp_path / "partial.ptts"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(out), ""))
    assert w.save_session()
    w.open(out)
    assert stale.stopped.is_set() and not w.job
    assert w.retry.isVisible() and not w.stop_btn.isVisible()
    assert w.current.answers == {"v5": "Сохранённый ответ", "v6": ""}
    w.receive(stale, w.current, "v5", "Опоздавший ответ")
    assert w.current.answers["v5"] == "Сохранённый ответ"
    w.retry.click()
    assert len(w.job.tasks) == 10
    assert all(row is not w.current for _, row, _ in w.job.tasks)
    wait_for_ocr(w)
    assert w.dirty and w.current.text == "Правка до конца OCR"
    assert w.rows[-1].answers and not load_session(out).page.rows[-1].answers


def test_save_as_and_docx_do_not_overwrite_old_session(window, tmp_path, monkeypatch):
    w = window
    w.selected = []
    w.example()
    w.editor.setPlainText("первое")
    original = tmp_path / "test.ptts"
    copied = tmp_path / "copy.ptts"
    docx = tmp_path / "result.docx"
    names = iter((original, copied, docx))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(next(names)), ""))
    QTest.keyClick(
        w, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
    )
    assert w.session_path == original
    w.editor.setPlainText("второе")
    w.save_session_btn.menu().actions()[0].trigger()
    assert w.session_path == copied
    assert load_session(original).page.rows[0].text == "первое"
    assert load_session(copied).page.rows[0].text == "второе"
    w.editor.setPlainText("третье")

    def preview(dlg):
        dlg.protect.setChecked(False)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ExportDialog, "exec", preview)
    w.export()
    assert w.dirty and w.session_path == copied
    assert Document(docx).paragraphs[0].text == "третье"
    assert load_session(copied).page.rows[0].text == "второе"
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Save)
    w.clear()
    assert not w.page and load_session(copied).page.rows[0].text == "третье"


def test_session_cancel_error_and_damaged_file_keep_changes(window, tmp_path, monkeypatch):
    w = window
    w.selected = []
    w.example()
    w.editor.setPlainText("Сохранить правки")
    original = w.page
    messages = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: messages.append(args[-1]))
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Save)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: ("", ""))
    w.close()
    assert w.isVisible() and w.dirty and w.page is original and not w.closing
    bad = tmp_path / "missing" / "session.ptts"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(bad), ""))
    w.clear()
    assert messages and w.dirty and w.page is original and not w.session_path
    broken = tmp_path / "broken.ptts"
    broken.write_bytes(b"bad")
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Discard)
    w.open(broken)
    assert len(messages) == 2 and w.page is original and w.current.text == "Сохранить правки"
    assert w.dirty and w.editor.toPlainText() == w.current.text
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", lambda *a: (str(broken.with_suffix("")), "")
    )
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.No)
    assert not w.save_session() and w.dirty and broken.read_bytes() == b"bad"


def test_session_with_no_rows_and_disabled_exclusion(window, tmp_path, monkeypatch):
    w = window
    w.selected = []
    w.install(Image.new("RGB", (800, 400), "white"))
    disabled = Mark((50, 25, 120, 86), "area")
    w.apply_exclusions(w.page.exclusions.add(disabled).all(False))
    assert w.dirty and not w.rows and not w.save.isEnabled()
    path = tmp_path / "empty.ptts"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(path), ""))
    assert w.save_session()
    w.clear()
    w.exclude_at_start.click()
    w.open(path)
    assert w.index == -1 and not w.rows and not w.selected and w.canvas.drawing
    assert w.page.exclusions.items[0].box == disabled.box
    assert not w.page.exclusions.selected and not w.dirty


def test_external_session_change_requires_confirmation(window, tmp_path, monkeypatch):
    w = window
    w.selected = []
    w.example()
    path = tmp_path / "external.ptts"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(path), ""))
    assert w.save_session()
    w.editor.setPlainText("Правка в приложении")
    path.write_bytes(b"Changed elsewhere")
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.No)
    assert not w.save_session() and w.dirty
    assert path.read_bytes() == b"Changed elsewhere"
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
    assert w.save_session() and not w.dirty
    assert load_session(path).page.rows[0].text == "Правка в приложении"
    assert QApplication.overrideCursor() is None
