"""Явные настройки локальной сессии и предварительный просмотр экспорта."""

from contextlib import contextmanager
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QVBoxLayout,
)

from .review import NAMES, Row, unavailable
from .widgets import STYLE, bar, box, button, text


@contextmanager
def wait_cursor():
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        yield
    finally:
        QApplication.restoreOverrideCursor()


def destination(parent, title: str, suggested: str, file_filter: str) -> Path | None:
    filename, _ = QFileDialog.getSaveFileName(parent, title, suggested, file_filter)
    if not filename:
        return None
    path = Path(filename)
    suffix = Path(suggested).suffix
    if path.suffix.lower() == suffix.lower():
        return path  # При совпадении имён системный диалог уже проверил замену.
    path = Path(filename + suffix)
    if (
        path.exists()
        and QMessageBox.question(
            parent,
            "Файл существует",
            f"Заменить существующий файл {suffix}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        != QMessageBox.StandardButton.Yes
    ):
        return None
    return path


def ask_save_session(parent) -> QMessageBox.StandardButton:
    dialog = QMessageBox(parent)
    dialog.setWindowTitle("Несохранённые изменения")
    dialog.setText("Сохранить сессию сверки перед закрытием листа?")
    dialog.setInformativeText(
        "Файл .ptts содержит фото, рамки, исключения и текст без пароля. "
        "Выберите личную папку вне облачной синхронизации."
    )
    buttons = QMessageBox.StandardButton
    dialog.setStandardButtons(buttons.Save | buttons.Discard | buttons.Cancel)
    dialog.button(buttons.Save).setText("Сохранить сессию")
    dialog.button(buttons.Discard).setText("Не сохранять")
    dialog.button(buttons.Cancel).setText("Отмена")
    dialog.setDefaultButton(buttons.Cancel)
    try:
        return buttons(dialog.exec())
    finally:
        dialog.deleteLater()


class ModelsDialog(QDialog):
    def __init__(self, parent, selected):
        super().__init__(parent)
        self.setWindowTitle("Модели")
        self.setStyleSheet(STYLE)
        self.setMinimumWidth(440)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(14)
        layout.addWidget(text("Модели распознавания", "title"))
        layout.addWidget(
            text(
                "Выберите один или несколько вариантов. Обработка идёт на этом устройстве.",
                "hint",
                True,
            )
        )
        frame, choices = box(style="card", pad=16, gap=12)
        self.choices = {}
        labels = {
            "vl": "Печатный текст · Metal",
            "v6-ru": "Русский и английский",
            "v5": "Русский и английский",
            "v6": "Латиница и цифры",
            "trocr": "Русская рукопись",
            "apple": "Встроенная модель macOS",
        }
        for name, title in NAMES.items():
            hint = unavailable(name)
            cb = QCheckBox(title)
            cb.setEnabled(not hint)
            cb.setChecked(name in selected and not hint)
            self.choices[name] = cb
            choices.addWidget(bar(cb, None, text(hint or labels[name], "small")))
        layout.addWidget(frame)
        layout.addWidget(
            text(
                "Для TrOCR выделите пометку отдельной рамкой. Снятие отметки скрывает ответ, ручные правки сохраняются.",
                "hint",
                True,
            )
        )
        layout.addWidget(
            bar(
                None,
                button("Отмена", slot=self.reject),
                button("Применить", slot=self.accept, style="primary"),
            )
        )

    def selected(self):
        return [name for name, cb in self.choices.items() if cb.isChecked()]


class ExportDialog(QDialog):
    def __init__(self, parent, rows: list[Row]):
        super().__init__(parent)
        self.setStyleSheet(STYLE)
        self.setWindowTitle("Сохранить DOCX")
        self.resize(620, 520)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        layout.addWidget(text("Итоговый текст", "title"))
        info = [f"Проверено {sum(row.checked for row in rows)} из {len(rows)}"]
        blank = sum(not row.text.strip() for row in rows)
        if blank:
            info.append(f"Пустых строк — {blank}")
        layout.addWidget(text("  ·  ".join(info), "hint"))
        self.lines = [row.text for row in rows]
        result = QPlainTextEdit()
        result.setReadOnly(True)
        result.setPlainText("\n".join(self.lines))
        result.setMinimumHeight(132)
        layout.addWidget(result, 1)
        layout.addWidget(
            text(
                "В файл войдут все строки, включая непроверенные. Фото и другие варианты распознавания в файл не попадут.",
                "hint",
                True,
            )
        )
        self.protect = QCheckBox("Защитить DOCX паролем на открытие")
        self.protect.setChecked(True)
        layout.addWidget(self.protect)
        self.password = QLineEdit()
        self.repeat = QLineEdit()
        for edit, hint in ((self.password, "Пароль для Word"), (self.repeat, "Повторите пароль")):
            edit.setEchoMode(QLineEdit.EchoMode.Password)
            edit.setPlaceholderText(hint)
            edit.setInputMethodHints(
                Qt.InputMethodHint.ImhHiddenText | Qt.InputMethodHint.ImhSensitiveData
            )
        self.inputs = bar(self.password, self.repeat)
        layout.addWidget(self.inputs)
        self.note = text("", "hint", True)
        self.note.setMinimumHeight(38)
        layout.addWidget(self.note)
        self.submit = button("Сохранить как…", "save", self.accept, "primary")
        layout.addWidget(bar(None, button("Отмена", slot=self.reject), self.submit))
        self.protect.toggled.connect(self.validate)
        self.password.textChanged.connect(self.validate)
        self.repeat.textChanged.connect(self.validate)
        self.validate()

    def validate(self):
        protected = self.protect.isChecked()
        self.inputs.setVisible(protected)
        matching = bool(self.password.text()) and self.password.text() == self.repeat.text()
        self.submit.setEnabled(not protected or matching)
        if not protected:
            self.note.setText(
                "Без пароля содержимое доступно всем, кто получит файл. Выберите папку вне облачной синхронизации."
            )
        elif self.repeat.text() and not matching:
            self.note.setText("Пароли не совпадают.")
        else:
            self.note.setText(
                "Защита DOCX экспериментальная. Используйте отдельный пароль и проверьте открытие в Word до закрытия окна."
            )

    def key(self):
        return self.password.text() if self.protect.isChecked() else None
