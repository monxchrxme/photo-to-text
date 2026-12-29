"""Настольное приложение для посрочной сверки. Команда запуска — photo-text gui."""

from pathlib import Path

from PIL import Image
from PySide6.QtCore import QSignalBlocker, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut, QTextOption
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
)

from .data import sheets
from .dialogs import ExportDialog, ModelsDialog
from .models import disable_network_features
from .review import (
    EXTENSIONS,
    NAMES,
    Box,
    Row,
    character_hint,
    detect,
    highlight,
    open_photo,
    unavailable,
)
from .widgets import STYLE, TEAL, Canvas, bar, box, button, icon, text
from .word import save_docx
from .worker import Job, ReaderWorker


class Window(QMainWindow):
    request = Signal(object)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Photo to Text")
        self.setStyleSheet(STYLE)
        self.setWindowIcon(icon("logo", TEAL, 40))
        self.setMinimumSize(940, 650)
        self.resize(1260, 820)
        self.setAcceptDrops(True)
        self.image = None
        self.rows: list[Row] = []
        self.index = -1
        self.dirty = False
        self.job = None
        self.closing = False
        self.selected = [m for m in NAMES if not unavailable(m) and m != "trocr"][:3]
        self.thread = QThread(self)
        self.worker = ReaderWorker()
        self.worker.moveToThread(self.thread)
        self.thread.finished.connect(self.worker.deleteLater)
        self.request.connect(self.worker.run)
        self.worker.progress.connect(self.progress)
        self.worker.answer.connect(self.receive)
        self.worker.finished.connect(self.done)

        root, layout = box(gap=0)
        self.setCentralWidget(root)
        header, top = box(horizontal=True, style="bar", pad=(24, 14, 24, 14), gap=12)
        logo = text()
        logo.setPixmap(icon("logo", "#ffffff", 26).pixmap(26, 26))
        logo.setStyleSheet("background:#096c62;padding:7px;border-radius:10px;")
        top.addWidget(logo)
        top.addWidget(text("Photo to Text", "brand"))
        top.addWidget(text("Локальная обработка", "status"))
        top.addStretch()
        self.models = button("Модели", "settings", self.configure)
        self.save = button("Сохранить DOCX", "save", self.export, "primary")
        self.open_btn = button("Открыть фото", "open", self.choose)
        for w in (self.models, self.open_btn, self.save):
            top.addWidget(w)
        layout.addWidget(header)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.welcome())
        self.stack.addWidget(self.workspace())
        layout.addWidget(self.stack, 1)
        self.set_start()
        self.thread.start()
        for key, fn in [
            (QKeySequence.StandardKey.Open, self.choose),
            (QKeySequence.StandardKey.Save, self.export),
            ("Ctrl+Return", self.confirm),
            ("Alt+Down", lambda: self.step(1)),
            ("Alt+Up", lambda: self.step(-1)),
            ("Escape", self.end_draw),
        ]:
            QShortcut(QKeySequence(key), self, activated=fn)

    @property
    def current(self):
        return self.rows[self.index] if 0 <= self.index < len(self.rows) else None

    def welcome(self):
        page, layout = box(pad=28)
        layout.addStretch()
        card, inside = box(style="card", pad=(60, 44, 60, 42), gap=16)
        card.setFixedWidth(620)
        mark = text()
        mark.setPixmap(icon("photo", TEAL, 40).pixmap(40, 40))
        mark.setStyleSheet("background:#e2f2ef;padding:18px;border-radius:21px;")
        inside.addWidget(mark, 0, Qt.AlignmentFlag.AlignHCenter)
        inside.addWidget(text("Сверка текста по фото", "hero"), 0, Qt.AlignmentFlag.AlignHCenter)
        intro = text(
            "Перетащите снимок сюда или выберите его на устройстве.\nСравните ответы моделей и поправьте текст перед экспортом.",
            "hint",
        )
        intro.setAlignment(Qt.AlignmentFlag.AlignCenter)
        inside.addWidget(intro)
        inside.addSpacing(6)
        inside.addWidget(
            bar(
                None,
                button("Открыть фото", "open", self.choose, "primary"),
                button("Пробный лист", slot=self.example),
                None,
                gap=12,
            )
        )
        inside.addWidget(
            text("JPEG, HEIC, PNG, TIFF, WebP или BMP", "small"), 0, Qt.AlignmentFlag.AlignHCenter
        )
        layout.addWidget(card, 0, Qt.AlignmentFlag.AlignHCenter)
        lock = text()
        lock.setPixmap(icon("lock", TEAL, 16).pixmap(16, 16))
        layout.addWidget(
            bar(None, lock, text("Без отправки фото на сервер и автосохранения", "hint"), None)
        )
        layout.addStretch()
        return page

    def workspace(self):
        page, layout = box(pad=(18, 16, 18, 10), gap=8)
        split = QSplitter()
        split.setChildrenCollapsible(False)
        split.setHandleWidth(14)
        split.addWidget(self.original())
        split.addWidget(self.comparison())
        split.setSizes([650, 540])
        layout.addWidget(split, 1)
        self.status = text("", "hint")
        self.stop_btn = button("Остановить", "stop", self.cancel, "link")
        self.retry = button("Распознать ещё раз", slot=self.run_missing, style="link")
        self.clear_btn = button("Закрыть фото", "cross", self.clear, "link")
        layout.addWidget(bar(self.status, None, self.stop_btn, self.retry, self.clear_btn))
        return page

    def original(self):
        panel, layout = box(style="card", pad=(14, 12, 14, 12), gap=10)
        panel.setMinimumWidth(360)
        self.canvas = Canvas()
        self.canvas.picked.connect(self.select)
        self.canvas.drawn.connect(self.apply_box)
        self.scale = text("100%", "small")
        self.canvas.scaled.connect(lambda n: self.scale.setText(f"{n}%"))
        layout.addWidget(
            bar(
                text("Оригинал", "title"),
                None,
                button(pic="rotate", slot=self.rotate, style="tool", tip="Повернуть на 90°"),
                button(
                    pic="minus", slot=lambda: self.canvas.zoom(0.8), style="tool", tip="Уменьшить"
                ),
                self.scale,
                button(
                    pic="plus", slot=lambda: self.canvas.zoom(1.25), style="tool", tip="Увеличить"
                ),
                button(pic="fit", slot=self.canvas.fit, style="tool", tip="Вместить лист"),
                gap=4,
            )
        )
        layout.addWidget(self.canvas, 1)
        self.add = button(
            "Добавить", "plus", lambda: self.start_draw("add"), "tool", "Выделить ещё одну строку"
        )
        self.adjust = button(
            "Рамка",
            "crop",
            lambda: self.start_draw("move"),
            "tool",
            "Заново обвести текущую строку",
        )
        self.add.setCheckable(True)
        self.adjust.setCheckable(True)
        self.remove = button(
            pic="trash", slot=self.remove_row, style="tool", tip="Удалить строку из результата"
        )
        self.dimensions = text("", "small")
        layout.addWidget(bar(self.add, self.adjust, self.remove, None, self.dimensions, gap=5))
        self.help = text("", "hint", True)
        self.help.setMinimumHeight(34)
        layout.addWidget(self.help)
        return panel

    def comparison(self):
        panel, layout = box(style="card", pad=(18, 12, 18, 15), gap=8)
        panel.setMinimumWidth(456)
        self.title = text("", "title")
        self.previous = button(pic="left", slot=lambda: self.step(-1), tip="Предыдущая строка")
        self.next = button(pic="right", slot=lambda: self.step(1), tip="Следующая строка")
        self.checked = text("", "hint")
        layout.addWidget(bar(self.title, None, self.checked, self.previous, self.next))
        self.meter = QProgressBar()
        self.meter.setTextVisible(False)
        layout.addWidget(self.meter)
        self.detail = Canvas(detail=True)
        self.detail.setFixedHeight(86)
        layout.addWidget(
            bar(
                text("Фрагмент оригинала", "section"),
                None,
                button(
                    pic="minus",
                    slot=lambda: self.detail.zoom(0.8),
                    style="tool",
                    tip="Уменьшить фрагмент",
                ),
                button(
                    pic="plus",
                    slot=lambda: self.detail.zoom(1.25),
                    style="tool",
                    tip="Увеличить фрагмент",
                ),
                button(pic="fit", slot=self.detail.fit, style="tool", tip="Вместить фрагмент"),
                gap=2,
            )
        )
        layout.addWidget(self.detail)
        self.diff = text("", "small")
        self.diff.setToolTip(
            "Отличия от итогового текста выделены цветом. ∅ — пропуск, · — отличающийся пробел."
        )
        layout.addWidget(bar(text("Ответы моделей", "section"), None, self.diff))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumHeight(100)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner, choices = box(gap=7)
        self.variants = {}
        for name, title in NAMES.items():
            card, content = box(style="choice", pad=(12, 5, 12, 10), gap=1)
            use = button("Взять", slot=lambda _, m=name: self.take(m), style="link")
            label = text("", "mono", True)
            label.setTextFormat(Qt.TextFormat.RichText)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            content.addWidget(bar(text(title, "section"), None, use))
            content.addWidget(label)
            choices.addWidget(card)
            self.variants[name] = (card, label, use)
        choices.addStretch()
        scroll.setWidget(inner)
        layout.addWidget(scroll, 1)
        self.state = text("", "small")
        layout.addWidget(bar(text("Итоговый текст", "section"), None, self.state))
        self.editor = QPlainTextEdit()
        self.editor.setPlaceholderText("Выберите ответ модели или введите текст вручную")
        self.editor.setFixedHeight(86)
        self.editor.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.editor.setInputMethodHints(
            Qt.InputMethodHint.ImhNoPredictiveText | Qt.InputMethodHint.ImhSensitiveData
        )
        self.editor.textChanged.connect(self.edited)
        self.editor.cursorPositionChanged.connect(self.inspect)
        layout.addWidget(self.editor)
        self.hint = text("", "small")
        layout.addWidget(self.hint)
        self.accept = button(
            "Подтвердить и далее",
            "check",
            self.confirm,
            "primary",
            "Подтвердить строку и перейти к непроверенной",
        )
        layout.addWidget(self.accept)
        return panel

    def set_start(self):
        self.stack.setCurrentIndex(0)
        self.save.hide()
        self.open_btn.hide()
        self.models.setText(f"Модели  ·  {len(self.selected)}")

    def choose(self):
        name, _ = QFileDialog.getOpenFileName(
            self, "Открыть фото", "", f"Фотографии ({EXTENSIONS})"
        )
        if name:
            self.open(Path(name))

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile():
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile():
            self.open(Path(urls[0].toLocalFile()))
            event.acceptProposedAction()

    def open(self, path):
        try:
            image = open_photo(path)
        except Exception:
            QMessageBox.warning(
                self,
                "Фото не открыто",
                "Выберите доступный снимок до 55 Мп в поддерживаемом формате.",
            )
            return
        if self.discard():
            self.install(image)

    def example(self):
        if self.discard():
            self.install(next(sheets(6, 42)).image.convert("RGB"))

    def install(self, image: Image.Image):
        self.cancel()
        self.image = image
        self.rows = [Row(b) for b in detect(image)]
        self.index = -1
        self.dirty = False
        self.stack.setCurrentIndex(1)
        self.open_btn.show()
        self.save.show()
        self.dimensions.setText(f"{image.width} × {image.height}")
        self.canvas.photo(image)
        self.end_draw()
        self.select(0)
        self.run_missing()
        if not self.rows:
            self.start_draw("add")

    def discard(self):
        return (
            not self.dirty
            or QMessageBox.question(
                self,
                "Несохранённые изменения",
                "Закрыть текущий лист без сохранения правок?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            == QMessageBox.StandardButton.Yes
        )

    def rotate(self):
        if self.image is not None and self.discard():
            self.install(self.image.transpose(Image.Transpose.ROTATE_270))

    def clear(self):
        if not self.discard():
            return
        self.cancel()
        self.image = None
        self.rows = []
        self.index = -1
        self.dirty = False
        self.canvas.photo(None)
        self.select(-1)
        self.set_start()

    def configure(self):
        dlg = ModelsDialog(self, self.selected)
        if dlg.exec():
            self.selected = dlg.selected()
            self.models.setText(f"Модели  ·  {len(self.selected)}")
            if self.image is not None:
                for row in self.rows:
                    row.suggest(self.selected)
                if self.current and self.current.text != self.editor.toPlainText():
                    self.sync_editor()
                self.run_missing()
        dlg.deleteLater()

    def select(self, index):
        self.end_draw()
        self.index = min(max(0, index), len(self.rows) - 1)
        row = self.current
        self.detail.photo(self.image.crop(row.box) if row else None)
        self.sync_editor()
        self.previous.setEnabled(self.index > 0)
        self.next.setEnabled(self.index + 1 < len(self.rows))
        self.adjust.setEnabled(bool(row))
        self.remove.setEnabled(bool(row))
        self.editor.setEnabled(bool(row))
        self.title.setText(
            f"Строка {self.index + 1} из {len(self.rows)}" if row else "Выделите строку"
        )
        self.update_review()

    def step(self, delta):
        if self.current and 0 <= self.index + delta < len(self.rows):
            self.select(self.index + delta)

    def update_review(self):
        self.canvas.mark(self.rows, self.index)
        count = sum(row.checked for row in self.rows)
        self.meter.setRange(0, max(len(self.rows), 1))
        self.meter.setValue(count)
        self.checked.setText(f"Проверено {count}/{len(self.rows)}")
        self.accept.setEnabled(bool(self.current))
        self.accept.setText(
            "Проверено"
            if self.current and self.current.checked
            else "Подтвердить и далее"
            if len(self.rows) - count > 1
            else "Подтвердить строку"
        )
        self.update_choices()

    def update_choices(self):
        row = self.current
        for key, (card, label, use) in self.variants.items():
            card.setVisible(bool(row) and key in self.selected)
            answer = row.answers.get(key) if row else None
            if answer is None:
                msg = (
                    "Не удалось распознать"
                    if row and key in row.errors
                    else "Распознавание…"
                    if self.job
                    else "Нет ответа"
                )
            elif not answer:
                msg = "Текст не найден"
            else:
                msg = highlight(row.text, answer)
            label.setText(msg)
            same = bool(answer) and answer == row.text
            use.setText("Совпадает" if same else "Взять")
            use.setEnabled(bool(answer) and not same)
        self.state.setText(
            "Подтверждено"
            if row and row.checked
            else "Ручная правка"
            if row and row.manual
            else "Черновик"
        )
        differs = row and any(row.answers[k] != row.text for k in self.selected if k in row.answers)
        self.diff.setText(
            "Выделены отличия от итога"
            if differs
            else "Ручной режим"
            if not self.selected
            else "Сверьте с оригиналом"
        )
        self.save.setEnabled(self.job is None and any(r.text.strip() for r in self.rows))

    def sync_editor(self):
        with QSignalBlocker(self.editor):
            self.editor.setPlainText(self.current.text if self.current else "")
        self.inspect()

    def inspect(self):
        self.hint.setText(
            character_hint(self.editor.toPlainText(), self.editor.textCursor().position())
        )

    def edited(self):
        if self.current:
            self.current.edit(self.editor.toPlainText())
            self.dirty = True
            self.inspect()
            self.update_review()

    def take(self, name):
        if self.current and name in self.current.answers:
            self.editor.selectAll()
            self.editor.insertPlainText(self.current.answers[name])
            self.editor.setFocus()

    def confirm(self):
        if not self.current:
            return
        if not self.current.text.strip():
            self.editor.setFocus()
            self.status.setText("Сначала введите текст или удалите пустую строку.")
            return
        self.current.checked = True
        self.dirty = True
        for offset in range(1, len(self.rows) + 1):
            idx = (self.index + offset) % len(self.rows)
            if not self.rows[idx].checked:
                self.select(idx)
                return
        self.update_review()
        self.status.setText("Все строки проверены. Можно сохранить документ.")

    def start_draw(self, mode):
        if self.draw_mode == mode:
            self.end_draw()
            return
        self.draw_mode = mode
        self.add.setChecked(mode == "add")
        self.adjust.setChecked(mode == "move")
        self.canvas.draw_mode(True)
        self.help.setText(
            "Обведите новую строку на фото. Esc — отмена."
            if mode == "add"
            else "Обведите текущую строку заново. Esc — отмена."
        )

    def end_draw(self):
        self.draw_mode = None
        self.add.setChecked(False)
        self.adjust.setChecked(False)
        self.canvas.draw_mode(False)
        self.help.setText(
            "Нажмите на строку для сверки. Если строка пропущена, выберите «Добавить» и обведите её."
        )

    def apply_box(self, box: Box):
        if self.draw_mode == "move" and self.current:
            row = self.current
            row.move(box)
        else:
            row = Row(box)
            self.rows.append(row)
        self.rows.sort(key=lambda r: (r.box[1] + r.box[3], r.box[0]))
        self.dirty = True
        self.select(self.rows.index(row))
        self.run_missing()

    def remove_row(self):
        if (
            self.current
            and QMessageBox.question(
                self,
                "Удалить строку",
                "Исключить эту строку из итогового текста?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            == QMessageBox.StandardButton.Yes
        ):
            self.rows.pop(self.index)
            self.dirty = True
            self.select(self.index)
            self.run_missing()

    def run_missing(self):
        self.cancel()
        tasks = [(m, r, r.box) for m in self.selected for r in self.rows if m not in r.answers]
        if tasks:
            self.job = Job(self.image, tasks)
            self.status.setText("Подготовка моделей…")
            self.retry.hide()
            self.stop_btn.show()
            self.request.emit(self.job)
        else:
            self.status.setText(
                "Выделите строку на фото."
                if not self.rows
                else "Ручной режим"
                if not self.selected
                else "Распознавание завершено"
            )
        self.update_choices()

    def cancel(self):
        if self.job:
            self.job.stopped.set()
            self.job = None
        self.stop_btn.hide()
        self.status.setText("Распознавание остановлено")
        self.retry.setVisible(any(m not in r.answers for r in self.rows for m in self.selected))
        self.update_choices()

    def progress(self, job, name, i):
        if job is self.job:
            self.status.setText(f"{NAMES[name]}   ·   {i + 1} из {len(job.tasks)}")

    def receive(self, job, row, name, answer):
        if job is not self.job:
            return
        before = row.text
        row.receive(name, answer, self.selected)
        if row is self.current:
            if row.text != before:
                self.sync_editor()
            self.update_choices()

    def done(self, job):
        if job is not self.job:
            return
        self.job = None
        self.stop_btn.hide()
        failed = any(m in r.errors for r in self.rows for m in self.selected)
        self.retry.setVisible(failed)
        self.status.setText(
            "Часть ответов недоступна. Проверьте модели." if failed else "Распознавание завершено"
        )
        self.update_choices()

    def export(self):
        if not self.image or not self.save.isEnabled():
            return
        dlg = ExportDialog(self, self.rows)
        try:
            if not dlg.exec():
                return
            filename, _ = QFileDialog.getSaveFileName(
                self, "Сохранить документ", "Результат.docx", "Word (*.docx)"
            )
            if not filename:
                return
            dest = Path(filename)
            if dest.suffix.lower() != ".docx":
                dest = Path(filename + ".docx")
                if (
                    dest.exists()
                    and QMessageBox.question(
                        self,
                        "Файл существует",
                        "Заменить существующий DOCX?",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                        QMessageBox.StandardButton.No,
                    )
                    != QMessageBox.StandardButton.Yes
                ):
                    return
            try:
                save_docx(dest, dlg.lines, dlg.key())
            except Exception:
                QMessageBox.warning(
                    self,
                    "Не удалось сохранить",
                    "Проверьте доступ к папке и текст. Попробуйте сохранить ещё раз. Правки остались в окне.",
                )
                return
            self.dirty = False
            self.status.setText(
                "DOCX сохранён с паролем" if dlg.key() else "DOCX сохранён без пароля"
            )
        finally:
            dlg.password.clear()
            dlg.repeat.clear()
            dlg.deleteLater()

    def closeEvent(self, event):
        if not self.closing:
            if not self.discard():
                event.ignore()
                return
            self.closing = True
            self.cancel()
            self.thread.quit()
        if self.thread.isRunning():
            event.ignore()
            self.setEnabled(False)
            self.status.setText("Завершение обработки…")
            QTimer.singleShot(60, self.close)
        else:
            event.accept()


def launch():
    disable_network_features()
    app = QApplication.instance() or QApplication(["Photo to Text"])
    app.setApplicationName("Photo to Text")
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    app.setStyle("Fusion")
    window = Window()
    window.show()
    try:
        return app.exec()
    finally:
        # Выход через системное меню macOS возможен и при активной задаче.
        if window.job:
            window.job.stopped.set()
        window.thread.quit()
        window.thread.wait()
