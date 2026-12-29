"""Настольное приложение для посрочной сверки. Команда запуска — photo-text gui."""

from pathlib import Path

from PIL import Image
from PySide6.QtCore import QSignalBlocker, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut, QTextCursor, QTextOption
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
)

from .annotations import annotate
from .data import sheets
from .dialogs import ExportDialog, ModelsDialog, ask_save_session, destination, wait_cursor
from .document import Page
from .mark_dialog import AllMarks, MarksDialog
from .marks import Exclusions
from .models import disable_network_features
from .review import (
    EXTENSIONS,
    NAMES,
    Box,
    Row,
    character_hint,
    highlight,
    open_photo,
    unavailable,
)
from .review_widgets import DocumentView, Panels
from .session import SUFFIX, Session, SessionError, ViewState, load_session, save_session
from .storage import file_version
from .widgets import STYLE, TEAL, Canvas, bar, box, button, icon, session_button, text
from .word import save_docx
from .worker import Job, ReaderWorker

SESSION_FILTER = f"Сессия Photo to Text (*{SUFFIX})"


class Window(QMainWindow):
    request = Signal(object)
    release = Signal()

    def __init__(self):
        super().__init__()
        self.setStyleSheet(STYLE)
        self.setWindowIcon(icon("logo", TEAL, 40))
        self.setMinimumSize(940, 650)
        self.resize(1260, 820)
        self.setAcceptDrops(True)
        self.page: Page | None = None
        self.index = -1
        self.job = None
        self.bind_session(None)
        self.closing = False
        self.draw_mode = None
        self.selected = [m for m in NAMES if not unavailable(m) and m != "trocr"][:3]
        self.thread = QThread(self)
        self.worker = ReaderWorker()
        self.worker.moveToThread(self.thread)
        self.thread.finished.connect(self.worker.release)
        self.thread.finished.connect(self.worker.deleteLater)
        self.request.connect(self.worker.run)
        self.release.connect(self.worker.release)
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
        self.local_badge = text("Локальная обработка", "status")
        top.addWidget(self.local_badge)
        top.addStretch()
        self.models = button("Модели", "settings", self.configure)
        self.save = button("Сохранить DOCX", "save", self.export, "primary")
        self.open_btn = button("Открыть", "open", self.choose, tip="Открыть фото или сессию")
        self.save_session_btn = session_button(
            self.save_session, lambda: self.save_session(save_as=True), self.choose_session
        )
        for w in (self.models, self.open_btn, self.save_session_btn, self.save):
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
            ("Ctrl+Shift+S", self.save_session),
            ("Ctrl+Shift+O", self.choose_session),
            ("Ctrl+Return", self.confirm),
            ("Alt+Down", lambda: self.step(1)),
            ("Alt+Up", lambda: self.step(-1)),
            ("Escape", self.escape),
        ]:
            QShortcut(QKeySequence(key), self, activated=fn)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.local_badge.setVisible(self.width() >= 1080)

    def bind_session(self, path: Path | None):
        self.session_path = path
        self._session_version = file_version(path) if path else None
        self.dirty = False

    @property
    def dirty(self):
        return self._dirty

    @dirty.setter
    def dirty(self, changed: bool):
        self._dirty = changed
        name = f" — {self.session_path.name}" if self.session_path else ""
        self.setWindowTitle(f"Photo to Text{name}" + (" *" if changed else ""))
        if changed and not self.job:
            self.status.setText("Изменения не сохранены")

    @property
    def image(self) -> Image.Image | None:
        return self.page.original if self.page else None

    @property
    def rows(self) -> list[Row]:
        return self.page.rows if self.page else []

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
            "Перетащите сюда фото или сохранённую сессию.\nСравните ответы моделей и поправьте текст перед экспортом.",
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
        self.exclude_at_start = QCheckBox("Сразу исключить крупные пометки")
        self.exclude_at_start.setToolTip(
            "Применить фильтр к следующему листу до поиска строк. Выбор можно изменить над фото."
        )
        inside.addWidget(self.exclude_at_start, 0, Qt.AlignmentFlag.AlignHCenter)
        inside.addWidget(box(style="line")[0])
        self.open_session_btn = button("Открыть сессию", "resume", self.choose_session)
        inside.addWidget(self.open_session_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        inside.addWidget(
            text("В файле .ptts хранятся фото, рамки и текст без пароля", "small"),
            0,
            Qt.AlignmentFlag.AlignHCenter,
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
        self.columns = Panels(
            Qt.Orientation.Horizontal, [self.original(), self.comparison()], [650, 540]
        )
        layout.addWidget(self.columns, 1)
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
        self.all_marks = AllMarks()
        self.all_marks.clicked.connect(self.toggle_all)
        self.choose_marks = button(
            "Выбрать…",
            slot=self.choose_exclusions,
            style="link",
            tip="Выбрать пометки или скрыть область вручную",
        )
        layout.addWidget(
            bar(text("Пометки", "section"), None, self.all_marks, self.choose_marks, gap=4)
        )
        photo, content = box(gap=6)
        content.addWidget(self.canvas, 1)
        self.add = button(
            "Добавить",
            "plus",
            lambda: self.start_draw("add"),
            "tool",
            "Создать новый абзац по рамке",
        )
        self.adjust = button(
            "Рамка",
            "crop",
            lambda: self.start_draw("move"),
            "tool",
            "Изменить границы текущего абзаца",
        )
        self.add.setCheckable(True)
        self.adjust.setCheckable(True)
        self.remove = button(
            pic="trash", slot=self.remove_row, style="tool", tip="Удалить строку из результата"
        )
        self.dimensions = text("", "small")
        content.addWidget(bar(self.add, self.adjust, self.remove, None, self.dimensions, gap=5))
        self.help = text("", "hint", True)
        self.help.setMinimumHeight(34)
        content.addWidget(self.help)
        self.document_panel, document = box(gap=3)
        self.document = DocumentView()
        self.document.picked.connect(self.select)
        self.document.activated.connect(lambda _: self.editor.setFocus())
        self.toggle_document = button("Скрыть", slot=self.fold_document, style="link")
        self.toggle_document.setCheckable(True)
        self.document_title = text("Текст документа", "section")
        self.document_title.setToolTip("Номера слева и отметки проверки в DOCX не попадут")
        document.addWidget(bar(self.document_title, None, self.toggle_document))
        document.addWidget(self.document, 1)
        self.left_panes = Panels(Qt.Orientation.Vertical, [photo, self.document_panel], [352, 216])
        layout.addWidget(self.left_panes, 1)
        return panel

    def fold_document(self, hidden):
        if hidden:
            self._left_sizes = self.left_panes.sizes()
            self._document_height = self.document_panel.maximumHeight()
        self.toggle_document.setText("Показать" if hidden else "Скрыть")
        self.document.setVisible(not hidden)
        self.document_panel.setMaximumHeight(
            self.toggle_document.sizeHint().height() if hidden else self._document_height
        )
        self.left_panes.handle(1).setEnabled(not hidden)
        self.left_panes.setHandleWidth(1 if hidden else 14)
        if not hidden:
            self.left_panes.setSizes(self._left_sizes)
            self.document.reveal()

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
        fragment, detail_layout = box(gap=5)
        self.detail = Canvas(detail=True)
        self.detail_title = text("Фрагмент оригинала", "section")
        self.show_input = QCheckBox("Вход OCR")
        self.show_input.setToolTip("Сравнить оригинал с фрагментом после исключения пометок")
        self.show_input.toggled.connect(lambda _: self.show_detail(keep_view=True))
        detail_layout.addWidget(
            bar(
                self.detail_title,
                None,
                self.show_input,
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
        detail_layout.addWidget(self.detail, 1)
        answers, answers_layout = box(gap=5)
        self.diff = text("", "small")
        self.diff.setToolTip(
            "Отличия от итогового текста выделены цветом. ∅ — пропуск, · — отличающийся пробел."
        )
        answers_layout.addWidget(bar(text("Ответы моделей", "section"), None, self.diff))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumHeight(78)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner, choices = box(gap=5)
        self.variants = {}
        for name, title in NAMES.items():
            card, content = box(style="choice", pad=(12, 4, 12, 7), gap=1)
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
        answers_layout.addWidget(scroll, 1)
        edit, edit_layout = box(gap=5)
        self.state = text("", "small")
        self.expand = button("Развернуть", "expand", self.expand_editor, "link")
        self.expand.setCheckable(True)
        self.expand.setToolTip("Развернуть поле ввода на всю правую панель")
        edit_layout.addWidget(bar(text("Итоговый текст", "section"), self.state, None, self.expand))
        self.editor = QPlainTextEdit()
        self.editor.setAccessibleName("Итоговый текст текущего абзаца")
        self.editor.setPlaceholderText("Выберите ответ модели или введите текст вручную")
        self.editor.setMinimumHeight(60)
        self.editor.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.editor.setInputMethodHints(
            Qt.InputMethodHint.ImhNoPredictiveText | Qt.InputMethodHint.ImhSensitiveData
        )
        self.editor.textChanged.connect(self.edited)
        self.editor.cursorPositionChanged.connect(self.inspect)
        edit_layout.addWidget(self.editor, 1)
        self.hint = text("", "small")
        edit_layout.addWidget(self.hint)
        self.right_panes = Panels(
            Qt.Orientation.Vertical, [fragment, answers, edit], [118, 270, 143]
        )
        layout.addWidget(self.right_panes, 1)
        self.accept = button(
            "Подтвердить и далее",
            "check",
            self.confirm,
            "primary",
            "Подтвердить строку и перейти к непроверенной",
        )
        layout.addWidget(self.accept)
        return panel

    def expand_editor(self, expanded):
        if expanded:
            self._right_sizes = self.right_panes.sizes()
        self.expand.setText("Свернуть" if expanded else "Развернуть")
        self.expand.setToolTip(
            "Вернуться к сверке (Esc)" if expanded else "Развернуть поле ввода на всю правую панель"
        )
        self.expand.setIcon(icon("shrink" if expanded else "expand", TEAL))
        self.right_panes.widget(0).setVisible(not expanded)
        self.right_panes.widget(1).setVisible(not expanded and bool(self.selected))
        if not expanded:
            self.right_panes.setSizes(self._right_sizes)
        self.editor.setFocus()

    def escape(self):
        if self.draw_mode:
            self.end_draw()
        elif self.expand.isChecked():
            self.expand.click()

    def set_start(self):
        self.stack.setCurrentIndex(0)
        self.save.hide()
        self.save_session_btn.hide()
        self.open_btn.hide()
        self.models.setText(f"Модели  ·  {len(self.selected)}")

    def choose(self):
        name, _ = QFileDialog.getOpenFileName(
            self,
            "Открыть фото или сессию",
            "",
            f"Фото и сессии ({EXTENSIONS} *{SUFFIX});;{SESSION_FILTER};;Фотографии ({EXTENSIONS})",
        )
        if name:
            self.open(Path(name))

    def choose_session(self):
        name, _ = QFileDialog.getOpenFileName(self, "Открыть сессию", "", SESSION_FILTER)
        if name:
            self.open_session(Path(name))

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
        if path.suffix.lower() == SUFFIX:
            self.open_session(path)
            return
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
            self.install(annotate(next(sheets(6, 42)), 42))

    def install(self, image: Image.Image):
        self.show_page(Page(image, exclude_all=self.exclude_at_start.isChecked()))
        self.run_missing()

    def show_page(self, page: Page, index: int = 0, path: Path | None = None):
        self.cancel()
        if self.expand.isChecked():
            self.expand.click()
        self.release.emit()
        self.page = page
        self.bind_session(path)
        self.models.setText(f"Модели  ·  {len(self.selected)}")
        self.exclude_at_start.setChecked(False)
        self.all_marks.sync(self.page.exclusions)
        self.index = -1
        self.show_input.setChecked(False)
        self.stack.setCurrentIndex(1)
        self.open_btn.show()
        self.save_session_btn.show()
        self.save.show()
        self.dimensions.setText(f"{page.original.width} × {page.original.height}")
        self.canvas.photo(page.original)
        self.select(index)
        if not self.rows:
            self.start_draw("add")

    def discard(self):
        if not self.dirty:
            return True
        choice = ask_save_session(self)
        if choice == QMessageBox.StandardButton.Save:
            return self.save_session()
        return choice == QMessageBox.StandardButton.Discard

    def rotate(self):
        if self.image is not None and self.discard():
            self.install(self.image.transpose(Image.Transpose.ROTATE_270))

    def clear(self):
        if not self.discard():
            return
        self.cancel()
        self.release.emit()
        self.page = None
        self.bind_session(None)
        self.index = -1
        self.canvas.photo(None)
        self.select(-1)
        self.set_start()

    def choose_exclusions(self):
        if self.page is None:
            return
        dlg = MarksDialog(self, self.page.original, self.page.exclusions)
        try:
            if dlg.exec():
                self.apply_exclusions(dlg.state)
        finally:
            dlg.deleteLater()

    def toggle_all(self, on: bool):
        if self.page:
            self.apply_exclusions(self.page.exclusions.all(on))

    def apply_exclusions(self, state: Exclusions):
        if self.page is None or state == self.page.exclusions:
            return
        current = self.current
        changed = state.selected != self.page.exclusions.selected
        if changed:
            self.cancel()
        self.page.apply(state)
        self.all_marks.sync(state)
        self.dirty = True
        if changed:
            self.select(self.page.nearest(current))
            self.run_missing()
            if not self.rows:
                self.start_draw("add")

    def show_detail(self, *, keep_view=False):
        row = self.current
        active = bool(row and self.page and self.page.exclusions.selected)
        self.show_input.setVisible(active)
        filtered = active and self.show_input.isChecked()
        self.detail_title.setText("Фрагмент для OCR" if filtered else "Фрагмент оригинала")
        source = self.page.working if filtered else self.image
        self.detail.photo(source.crop(row.box) if row else None, keep_view=keep_view)

    def configure(self):
        dlg = ModelsDialog(self, self.selected)
        if dlg.exec():
            if self.page and self.selected != dlg.selected():
                self.dirty = True
            if set(self.selected) - set(dlg.selected()):
                self.release.emit()
            self.selected = dlg.selected()
            self.models.setText(f"Модели  ·  {len(self.selected)}")
            if self.image is not None:
                for row in self.rows:
                    old = row.text
                    row.suggest(self.selected)
                    if row.text != old:
                        self.document.refresh(row)
                if self.current and self.current.text != self.editor.toPlainText():
                    self.sync_editor()
                self.run_missing()
        dlg.deleteLater()

    def select(self, index):
        self.end_draw()
        self.index = min(max(0, index), len(self.rows) - 1)
        row = self.current
        self.document.sync(self.rows, self.index)
        self.document_title.setText(f"Текст документа  ·  {len(self.rows)}")
        self.show_detail()
        self.sync_editor()
        self.previous.setEnabled(self.index > 0)
        self.next.setEnabled(self.index + 1 < len(self.rows))
        self.adjust.setEnabled(bool(row))
        self.remove.setEnabled(bool(row))
        self.expand.setEnabled(bool(row) or self.expand.isChecked())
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
        remaining = len(self.rows) - count
        self.accept.setEnabled(bool(self.current and remaining))
        checked = bool(self.current and self.current.checked)
        if checked:
            action = "К следующей непроверенной" if remaining else "Все строки проверены"
        else:
            action = "Подтвердить и далее" if remaining > 1 else "Подтвердить строку"
        self.accept.setText(action)
        self.accept.setAccessibleName(action)
        self.accept.setToolTip(
            action
            if not remaining or checked
            else "Отметить строку проверенной. Все абзацы уже в списке документа."
        )
        self.update_choices()

    def update_choices(self):
        row = self.current
        self.right_panes.widget(1).setVisible(bool(self.selected) and not self.expand.isChecked())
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
            else "Ручной режим"
            if not self.selected
            else "Черновик"
        )
        differs = row and any(row.answers[k] != row.text for k in self.selected if k in row.answers)
        self.diff.setText("Выделены отличия от итога" if differs else "Сверьте с оригиналом")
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
            was_checked = self.current.checked
            self.current.edit(self.editor.toPlainText())
            self.document.refresh(self.current)
            self.dirty = True
            self.inspect()
            # Не прокручиваем увеличенный оригинал к рамке при каждом нажатии.
            if was_checked:
                if not self.draw_mode:
                    self.help.setText(f"Абзац {self.index + 1} изменён. Проверьте его ещё раз.")
                self.update_review()
            else:
                self.update_choices()

    def take(self, name):
        if self.current and name in self.current.answers:
            self.editor.selectAll()
            self.editor.insertPlainText(self.current.answers[name])
            self.editor.setFocus()

    def confirm(self):
        if not self.current or not self.accept.isEnabled():
            return
        if not self.current.text.strip():
            self.editor.setFocus()
            self.status.setText("Сначала введите текст или удалите пустую строку.")
            return
        number = self.index + 1
        if not self.current.checked:
            self.current.checked = True
            self.document.refresh(self.current)
            self.dirty = True
        for offset in range(1, len(self.rows) + 1):
            idx = (self.index + offset) % len(self.rows)
            if not self.rows[idx].checked:
                self.select(idx)
                self.help.setText(f"Абзац {number} проверен. Сейчас выбран абзац {idx + 1}.")
                return
        self.update_review()
        self.help.setText("Все абзацы проверены. Для записи в файл нажмите «Сохранить DOCX».")
        if not self.job:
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
            "Обведите строку, чтобы добавить новый абзац. Esc — отмена."
            if mode == "add"
            else f"Обведите заново строку {self.index + 1}. Изменится рамка этого абзаца. Esc — отмена."
        )

    def end_draw(self):
        self.draw_mode = None
        self.add.setChecked(False)
        self.adjust.setChecked(False)
        self.canvas.draw_mode(False)
        self.help.setText("Каждая рамка — один абзац. В DOCX войдут все строки, включая черновики.")

    def apply_box(self, box: Box):
        if self.page is None:
            return
        previous = self.index
        moving = self.current if self.draw_mode == "move" else None
        row = self.page.set_box(box, moving)
        self.dirty = True
        self.select(self.rows.index(row))
        if moving:
            self.document.refresh(row)
        if not moving:
            self.help.setText(
                f"Добавлен абзац {self.index + 1} из {len(self.rows)}. Порядок задают рамки сверху вниз."
            )
        elif previous == self.index:
            self.help.setText(
                f"Рамка абзаца {self.index + 1} обновлена. Его место в документе сохранилось."
            )
        else:
            self.help.setText(
                f"Рамка обновлена. Абзац переместился с позиции {previous + 1} на {self.index + 1}."
            )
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
            self.page.remove(self.current)
            self.dirty = True
            self.select(self.index)
            self.run_missing()

    def run_missing(self):
        self.cancel()
        if not self.page:
            return
        job = Job.pending(self.page, self.selected)
        if job.tasks:
            self.job = job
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
        if self.session_path:
            self.dirty = True
        if row.text != before:
            self.document.refresh(row)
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

    def view_state(self) -> ViewState:
        cursor = self.editor.textCursor()
        folded = self.toggle_document.isChecked()
        expanded = self.expand.isChecked()
        return ViewState(
            selection=(cursor.anchor(), cursor.position()),
            columns=tuple(self.columns.sizes()),
            left=tuple(self._left_sizes if folded else self.left_panes.sizes()),
            right=tuple(self._right_sizes if expanded else self.right_panes.sizes()),
            folded=folded,
            expanded=expanded,
            show_input=self.show_input.isChecked(),
            photo=self.canvas.view_state(),
            detail=self.detail.view_state(),
        )

    def restore_view(self, view: ViewState):
        if self.toggle_document.isChecked():
            self.toggle_document.click()
        self.columns.setSizes(view.columns)
        self.left_panes.setSizes(view.left)
        self.right_panes.setSizes(view.right)
        self.show_input.setChecked(view.show_input)
        if view.folded:
            self.toggle_document.click()
        if view.expanded:
            self.expand.click()
        self.canvas.restore_view(view.photo)
        self.detail.restore_view(view.detail)
        cursor = self.editor.textCursor()
        end = self.editor.document().characterCount() - 1
        anchor, position = view.selection
        cursor.setPosition(min(anchor, end))
        cursor.setPosition(min(position, end), QTextCursor.MoveMode.KeepAnchor)
        self.editor.setTextCursor(cursor)
        self.editor.setFocus()

    def save_session(self, *, save_as=False) -> bool:
        if self.page is None:
            return False
        target = self.session_path
        if target is None or save_as:
            suggested = (
                target.with_name(f"{target.stem} — копия{SUFFIX}") if target else f"Сверка{SUFFIX}"
            )
            target = destination(
                self, "Сохранить сессию без пароля в личной папке", str(suggested), SESSION_FILTER
            )
            if not target:
                return False
        elif file_version(target) != self._session_version:
            answer = QMessageBox.question(
                self,
                "Файл сессии изменился",
                "Файл на диске изменён или перемещён. Записать текущую сессию по прежнему пути? "
                "Чтобы оставить обе версии, выберите «Нет», затем «Сохранить сессию как…».",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return False
        session = Session(self.page, self.index, tuple(self.selected), self.view_state())
        try:
            with wait_cursor():
                save_session(target, session)
        except Exception as exc:
            message = (
                str(exc)
                if isinstance(exc, SessionError)
                else ("Проверьте доступ к папке и свободное место. Правки остались в окне.")
            )
            QMessageBox.warning(self, "Сессия не сохранена", message)
            return False
        self.bind_session(target)
        self.status.setText("Сессия сохранена локально без пароля")
        return True

    def open_session(self, path: Path):
        if not self.discard():
            return
        try:
            with wait_cursor():
                session = load_session(path)
        except Exception as exc:
            message = str(exc) if isinstance(exc, SessionError) else "Проверьте файл сессии."
            QMessageBox.warning(self, "Сессия не открыта", message)
            return
        self.selected = list(session.models)
        self.show_page(session.page, session.index, path)
        self.restore_view(session.view)
        # Возвращаем ровно сохранённые результаты. Новые задачи запускает пользователь.
        missing = any(m not in r.answers for r in self.rows for m in self.selected)
        self.retry.setVisible(missing)
        self.status.setText(
            "Сессия открыта. Есть незавершённые ответы." if missing else "Сессия открыта"
        )

    def export(self):
        if not self.image or not self.save.isEnabled():
            return
        dlg = ExportDialog(self, self.rows)
        try:
            if not dlg.exec():
                return
            dest = destination(self, "Сохранить документ", "Результат.docx", "Word (*.docx)")
            if not dest:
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
            status = "DOCX сохранён с паролем" if dlg.key() else "DOCX сохранён без пароля"
            self.status.setText(status + (" · Сессия не сохранена" if self.dirty else ""))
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
