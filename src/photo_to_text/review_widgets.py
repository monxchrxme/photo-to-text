"""Регулируемые панели сверки и список абзацев документа в порядке экспорта."""

from PySide6.QtCore import (
    QAbstractListModel,
    QModelIndex,
    QPointF,
    QRectF,
    QSignalBlocker,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QTextLayout, QTextOption
from PySide6.QtWidgets import (
    QAbstractItemView,
    QListView,
    QSplitter,
    QSplitterHandle,
    QStyle,
    QStyledItemDelegate,
)

from .review import Row
from .widgets import TEAL


class _Grip(QSplitterHandle):
    def __init__(self, orientation, parent):
        super().__init__(orientation, parent)
        self.setToolTip(
            "Перетащите границу для изменения размера. Двойной щелчок вернёт исходные пропорции."
        )
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)

    def paintEvent(self, event):
        if not self.isEnabled():
            return
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(TEAL if self.underMouse() else "#b1c2ce"))
            width, height = (4, 38) if self.orientation() == Qt.Orientation.Horizontal else (38, 4)
            painter.drawRoundedRect(
                QRectF((self.width() - width) / 2, (self.height() - height) / 2, width, height),
                2,
                2,
            )

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.splitter().reset_sizes()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)


class Panels(QSplitter):
    def __init__(self, orientation, panels, defaults):
        super().__init__(orientation)
        self.defaults = defaults
        self.setHandleWidth(14)
        self.setChildrenCollapsible(False)
        for panel in panels:
            self.addWidget(panel)
        self.reset_sizes()

    def createHandle(self):
        return _Grip(self.orientation(), self)

    def reset_sizes(self):
        self.setSizes(self.defaults)


class _Paragraphs(QAbstractListModel):
    """Показываем те же объекты Row, которые пользователь проверяет и сохраняет."""

    rows: tuple[Row, ...] = ()
    _source: list[Row] | None = None

    def sync(self, rows: list[Row]):
        # После фильтрации Page заменяет список, иногда сохраняя все рамки,
        # но сбрасывая ответы или подтверждения. Ручная правка рамок меняет список на месте.
        current = tuple(rows)
        if rows is not self._source or current != self.rows:
            self.beginResetModel()
            self._source = rows
            self.rows = current
            self.endResetModel()

    def rowCount(self, parent: QModelIndex | None = None):
        return 0 if parent is not None and parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return row.text
        if role == Qt.ItemDataRole.UserRole:
            return row.checked
        if role in (Qt.ItemDataRole.AccessibleTextRole, Qt.ItemDataRole.ToolTipRole):
            state = "проверен" if row.checked else "черновик" if row.text.strip() else "пустой"
            label = f"Абзац {index.row() + 1} · {state}"
            if role == Qt.ItemDataRole.AccessibleTextRole:
                return f"{label}  {row.text}"
            return f"{label}. Нажмите для сверки или дважды щёлкните для правки."


class _ParagraphDelegate(QStyledItemDelegate):
    """Переносим даже длинные значения без пробелов. Указатель и номер рисуем отдельно."""

    def layout(self, index):
        value = index.data()
        font = QFont("Menlo")
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setPixelSize(13)
        if not value.strip():
            value = "Пустой абзац"
            font.setItalic(True)
        lines = QTextLayout(value.replace("\n", "\u2028"), font)
        options = QTextOption()
        options.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        lines.setTextOption(options)
        lines.beginLayout()
        height = 0
        while (line := lines.createLine()).isValid():
            line.setLineWidth(max(1, self.parent().viewport().width() - 62))
            line.setPosition(QPointF(0, height))
            height += line.height()
        lines.endLayout()
        return lines

    def sizeHint(self, option, index):
        return QSize(1, max(30, round(self.layout(index).boundingRect().height()) + 12))

    def paint(self, painter, option, index):
        painter.save()
        painter.setClipRect(option.rect)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(option.rect)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        checked = index.data(Qt.ItemDataRole.UserRole)
        if selected or option.state & QStyle.StateFlag.State_MouseOver:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#e2f3ef" if selected else "#f0f5f8"))
            painter.drawRoundedRect(r.adjusted(0, 1, 0, -1), 6, 6)
        top = r.top()
        painter.setPen(QColor(TEAL if selected else "#586e81"))
        font = QFont(option.font)
        font.setPixelSize(12)
        font.setBold(selected)
        painter.setFont(font)
        painter.drawText(QRectF(1, top, 27, 29), Qt.AlignmentFlag.AlignCenter, str(index.row() + 1))
        if checked:
            painter.setPen(QPen(QColor(TEAL), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(32, top + 14), QPointF(36, top + 18))
            painter.drawLine(QPointF(36, top + 18), QPointF(43, top + 10))
        else:
            painter.setPen(QPen(QColor("#8ba1b1"), 1.2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(37, top + 14), 4, 4)
        painter.setPen(QColor("#172f43" if index.data().strip() else "#617485"))
        self.layout(index).draw(painter, QPointF(51, top + 6))
        painter.restore()


class DocumentView(QListView):
    picked = Signal(int)

    def __init__(self):
        super().__init__()
        self.setAccessibleName("Текст документа в порядке абзацев DOCX")
        self.setFrameShape(QListView.Shape.NoFrame)
        self.setMinimumHeight(66)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMouseTracking(True)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.paragraphs = _Paragraphs(self)
        self.setModel(self.paragraphs)
        self.setItemDelegate(_ParagraphDelegate(self))
        self.selectionModel().currentChanged.connect(self._picked)
        self._follow = QTimer(self)
        self._follow.setSingleShot(True)
        self._follow.timeout.connect(self.reveal)

    def reveal(self):
        current = self.currentIndex()
        if current.isValid():
            self.scrollTo(current)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.currentIndex().isValid():
            self._follow.start(0)

    def _picked(self, current, previous):
        if current.isValid():
            self.picked.emit(current.row())

    def sync(self, rows: list[Row], current: int):
        with QSignalBlocker(self):
            self.paragraphs.sync(rows)
            index = self.paragraphs.index(current, 0)
            self.setCurrentIndex(index)
            self.reveal()

    def refresh(self, row: Row):
        index = self.paragraphs.index(self.paragraphs.rows.index(row), 0)
        # Ответы выше по списку могут изменить высоту строк. Сохраняем
        # текущий абзац в поле зрения, если пользователь не прокрутил список сам.
        current = self.currentIndex()
        if (
            self.isVisible()
            and not self._follow.isActive()
            and index.row() <= current.row()
            and self.visualRect(current).intersects(self.viewport().rect())
        ):
            self._follow.start(0)
        self.paragraphs.dataChanged.emit(index, index)
        self.itemDelegate().sizeHintChanged.emit(index)
