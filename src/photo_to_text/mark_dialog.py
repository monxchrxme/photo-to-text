"""Предпросмотр и выбор исключений. Изменения попадают в документ только по «Применить»."""

from collections import deque

from PIL import Image
from PIL.ImageQt import ImageQt
from PySide6.QtCore import QSignalBlocker, QSize, Qt
from PySide6.QtGui import QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QListWidget,
    QListWidgetItem,
    QSpinBox,
    QVBoxLayout,
)

from .mark_canvas import MarkCanvas
from .marks import Exclusions, Mark
from .widgets import STYLE, bar, box, button, text

KINDS = {"ink": "Штрих", "brush": "Кисть", "area": "Область"}


class AllMarks(QCheckBox):
    """Три отображаемых состояния. Нажатие всегда выбирает все или снимает все."""

    def __init__(self):
        super().__init__()
        self.setTristate(True)
        self.setToolTip("Скрыть все отмеченные объекты от OCR или вернуть исходные пиксели")

    def nextCheckState(self):
        self.setCheckState(
            Qt.CheckState.Unchecked
            if self.checkState() == Qt.CheckState.Checked
            else Qt.CheckState.Checked
        )

    def sync(self, state: Exclusions):
        total, count = len(state.items), len(state.selected)
        self.setText(f"Исключить все · {count}/{total}")
        self.setEnabled(total > 0)
        with QSignalBlocker(self):
            self.setCheckState(
                Qt.CheckState.Unchecked
                if count == 0
                else Qt.CheckState.Checked
                if count == total
                else Qt.CheckState.PartiallyChecked
            )


def _thumbnail(image: Image.Image, mark: Mark) -> QIcon:
    left, top, right, bottom = mark.box
    w, h = right - left, bottom - top
    scale = min(128 / w, 64 / h)
    tile = image.resize((max(1, round(w * scale)), max(1, round(h * scale))), box=mark.box)
    return QIcon(QPixmap.fromImage(ImageQt(tile)))


class MarksDialog(QDialog):
    def __init__(self, parent, image: Image.Image, state: Exclusions):
        super().__init__(parent)
        self.setWindowTitle("Исключение пометок")
        self.setStyleSheet(STYLE)
        self.resize(1100, 700)
        self.setMinimumSize(845, 530)
        self.image = image
        self.state = state
        self._listed: tuple[Mark, ...] = ()
        self.history = deque(maxlen=32)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 16)
        layout.setSpacing(12)
        self.preview = button(
            "Вход OCR",
            "photo",
            self.preview_changed,
            tip="Показать лист так, как его увидят модели",
        )
        self.preview.setCheckable(True)
        self.canvas = MarkCanvas()
        self.canvas.photo(image)
        self.canvas.picked.connect(self.toggle)
        self.canvas.drawn.connect(lambda area: self.add(Mark(area, "area")))
        self.canvas.painted.connect(self.add)
        self.scale = text("100%", "small")
        self.canvas.scaled.connect(lambda n: self.scale.setText(f"{n}%"))
        layout.addWidget(
            bar(
                text("Пометки на фото", "title"),
                None,
                button(
                    pic="minus", slot=lambda: self.canvas.zoom(0.8), style="tool", tip="Уменьшить"
                ),
                self.scale,
                button(
                    pic="plus", slot=lambda: self.canvas.zoom(1.25), style="tool", tip="Увеличить"
                ),
                button(pic="fit", slot=self.canvas.fit, style="tool", tip="Вместить лист"),
                self.preview,
            )
        )
        body, panes = box(horizontal=True, gap=12)
        left, photo = box(style="card", pad=12, gap=10)
        photo.addWidget(self.tools())
        photo.addWidget(self.canvas, 1)
        self.hint = text("", "hint", True)
        self.hint.setMinimumHeight(36)
        photo.addWidget(self.hint)
        panes.addWidget(left, 1)
        panes.addWidget(self.choices())
        layout.addWidget(body, 1)
        self.apply_btn = button("Применить", slot=self.accept, style="primary")
        layout.addWidget(
            bar(
                text("Оригинал останется без изменений.", "hint"),
                None,
                button("Отмена", slot=self.reject),
                self.apply_btn,
            )
        )
        self.set_tool("pick")
        self.refresh()

    def tools(self):
        self.group = QButtonGroup(self)
        self.buttons = {}
        for tool, title in (("pick", "Выбор"), ("brush", "Кисть"), ("area", "Область")):
            btn = button(title, slot=lambda _, t=tool: self.set_tool(t), style="tool")
            btn.setCheckable(True)
            self.group.addButton(btn)
            self.buttons[tool] = btn
        self.width_box = QSpinBox()
        self.width_box.setRange(1, 501)
        self.width_box.setSingleStep(2)
        self.width_box.setSuffix(" пкс")
        self.width_box.setAccessibleName("Диаметр кисти в пикселях оригинала")
        self.width_box.valueChanged.connect(self.set_width)
        self.width_box.setValue(min(501, max(5, round(max(self.image.size) / 90))))
        self.undo_btn = button("Отменить шаг", slot=self.undo, style="link")
        QShortcut(QKeySequence.StandardKey.Undo, self, activated=self.undo)
        return bar(*self.buttons.values(), self.width_box, None, self.undo_btn, gap=4)

    def choices(self):
        right, layout = box(style="card", pad=12, gap=8)
        right.setFixedWidth(248)
        self.all_marks = AllMarks()
        self.all_marks.clicked.connect(lambda on: self.change(self.state.all(on)))
        layout.addWidget(self.all_marks)
        self.listing = QListWidget()
        self.listing.setAccessibleName("Выберите пометки для исключения")
        self.listing.setIconSize(QSize(64, 32))
        self.listing.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.listing.itemChanged.connect(lambda item: self.toggle(self.listing.row(item)))
        self.listing.currentRowChanged.connect(self.focus_mark)
        self.empty = text(
            "Крупных штрихов не найдено. Добавьте исключение кистью или выделите область.",
            "hint",
            True,
        )
        layout.addWidget(self.empty)
        layout.addWidget(self.listing, 1)
        self.delete = button("Удалить выделение", "trash", self.remove, "link")
        layout.addWidget(self.delete)
        return right

    def set_width(self, diameter: int):
        self.canvas.diameter = diameter

    def set_tool(self, tool: str):
        self.buttons[tool].setChecked(True)
        self.canvas.set_tool(tool)
        self.width_box.setEnabled(tool == "brush" and not self.preview.isChecked())
        self.hint.setText(
            {
                "pick": "Нажимайте на рамки или ставьте галочки в списке. Оранжевым выделено то, что будет скрыто от моделей.",
                "brush": "Проведите кистью по лишним штрихам. Настройте толщину так, чтобы сохранить соседние символы.",
                "area": "Обведите лишний объект. Вся область внутри прямоугольника, включая текст, будет скрыта от моделей.",
            }[tool]
        )

    def focus_mark(self, index: int):
        valid = 0 <= index < len(self.state.items)
        self.delete.setEnabled(
            valid and self.state.items[index].kind != "ink" and not self.preview.isChecked()
        )
        if valid and not self.canvas.fitted:
            x, y, r, b = self.state.items[index].box
            self.canvas.ensureVisible(x, y, r - x, b - y, 24, 24)

    def toggle(self, index: int):
        if 0 <= index < len(self.state.items):
            self.change(self.state.toggle(self.state.items[index]), index)

    def add(self, mark: Mark):
        self.change(self.state.add(mark), len(self.state.items))

    def remove(self):
        index = self.listing.currentRow()
        if index >= 0 and self.state.items[index].kind != "ink":
            self.change(self.state.remove(self.state.items[index]), index - 1)

    def change(self, state: Exclusions, focus: int = -1):
        if self.preview.isChecked() or state == self.state:
            return
        self.history.append(self.state)
        self.state = state
        self.refresh(focus)

    def undo(self):
        if self.history and not self.preview.isChecked():
            self.state = self.history.pop()
            self.refresh()

    def refresh(self, focus: int = -1):
        self.all_marks.sync(self.state)
        self.empty.setVisible(not self.state.items)
        self.undo_btn.setEnabled(bool(self.history))
        self.canvas.show_marks(self.state)
        with QSignalBlocker(self.listing):
            # Не уничтожаем элемент в его собственном обработчике itemChanged.
            if self._listed != self.state.items:
                self._listed = self.state.items
                self.listing.clear()
                for i, mark in enumerate(self._listed):
                    self.listing.addItem(
                        QListWidgetItem(
                            _thumbnail(self.image, mark), f"{i + 1}   {KINDS[mark.kind]}"
                        )
                    )
            for i, mark in enumerate(self.state.items):
                self.listing.item(i).setCheckState(
                    Qt.CheckState.Checked
                    if mark in self.state.selected
                    else Qt.CheckState.Unchecked
                )
            self.listing.setCurrentRow(focus)
        self.focus_mark(focus)

    def preview_changed(self, on: bool):
        self.set_tool("pick")
        for control in (
            *self.buttons.values(),
            self.listing,
            self.undo_btn,
            self.all_marks,
            self.delete,
        ):
            control.setEnabled(not on)
        self.preview.setText("К разметке" if on else "Вход OCR")
        self.canvas.photo(self.state.render(self.image) if on else self.image, keep_view=True)
        if on:
            self.hint.setText(
                "Такой лист используется для поиска строк и распознавания. Проверьте, остались ли видны все нужные знаки."
            )
        else:
            self.refresh(self.listing.currentRow())
