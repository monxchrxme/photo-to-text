"""Виджеты рабочего места для сверки фотографии."""

from PIL import Image
from PIL.ImageQt import ImageQt
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QIcon, QPainter, QPen, QPixmap, QTransform
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .review import Row

TEAL = "#096c62"
PAPER = "#ffffff"
ICONS = {
    "logo": "M3 9V5Q3 3 5 3H9 M15 3H19Q21 3 21 5V9 M21 15V19Q21 21 19 21H15 M9 21H5Q3 21 3 19V15 M7 9H17M7 13H17M7 17H12",
    "open": "M2 19V6Q2 4 4 4H9L12 7H20Q22 7 22 9V10M2 19L5 11H22L19 20H3Z",
    "save": "M6 3H15L20 8V21H4V3H6M14 3V9H20 M8 13H16M8 17H14",
    "session": "M5 3H17L21 7V21H3V3H5M7 3V10H16V3M7 21V14H17V21M13 6V7",
    "resume": "M3 11a9 9 0 1 1 2 7M3 5V11H9M12 7V12L16 14",
    "settings": "M3 7H7M11 7H21M3 17H13M17 17H21 M7 7a2 2 0 1 1 4 0a2 2 0 1 1 -4 0 M13 17a2 2 0 1 1 4 0a2 2 0 1 1 -4 0",
    "lock": "M5 10H19V21H5ZM8 10V7a4 4 0 0 1 8 0V10M12 14V17",
    "arrow": "M5 12H19M13 6L19 12L13 18",
    "left": "M15 5L8 12L15 19",
    "right": "M9 5L16 12L9 19",
    "plus": "M5 12H19 M12 5V19",
    "minus": "M5 12H19",
    "cross": "M6 6L18 18 M6 18L18 6",
    "check": "M4 13L9 18L20 6",
    "rotate": "M21 11a9 9 0 1 0 -2 7M21 4V11H14",
    "expand": "M4 10V4H10 M14 4H20V10 M20 14V20H14 M10 20H4V14 M4 4L10 10 M20 20L14 14",
    "shrink": "M10 4V10H4 M14 20V14H20 M4 4L10 10 M20 20L14 14",
    "fit": "M3 9V4H9 M15 4H21V9 M21 15V20H15 M9 20H3V15",
    "crop": "M5 2V17Q5 19 7 19H22M2 5H17Q19 5 19 7V22M10 14L21 3",
    "trash": "M3 6H21M9 6V3H15V6M5 6L6 21H18L19 6M10 10V17M14 10V17",
    "stop": "M6 6H18V18H6Z",
    "photo": "M3 4H21V20H3ZM3 17L9 11L13 15L17 11L21 15M14 8a1 1 0 1 1 2 0a1 1 0 1 1 -2 0",
}

STYLE = """
QWidget {font-size:14px; color:#1b3042; background:transparent;}
QMainWindow, QDialog {background:#f2f5f8;}
QFrame#card {background:white; border:1px solid #dce3e9; border-radius:14px;}
QFrame#bar {background:white; border-bottom:1px solid #dce3e9;}
QFrame#line {background:#e2e8ee; max-height:1px; min-height:1px;}
QLabel#title {font-size:18px; font-weight:650;}
QLabel#hero {font-size:29px;font-weight:700;letter-spacing:-0.6px;}
QLabel#brand {font-size:19px; font-weight:700; letter-spacing:-0.3px;}
QLabel#hint {color:#576c7f;font-size:13px;}
QLabel#status {background:#e6f5ee; color:#0a6654; border-radius:12px; font-size:12px; padding:5px 12px; font-weight:600;}
QLabel#badge {background:#fef0d9;color:#895419;border-radius:8px; padding:5px 9px; font-size:12px;}
QLabel#mono {font-family:"Menlo","DejaVu Sans Mono",monospace;font-size:15px;}
QLabel#section {font-size:13px;font-weight:600;color:#476073;}
QLabel#small {font-size:12px;color:#577085;}
QPushButton, QToolButton {background:#ffffff; color:#233b4b; padding:8px 13px; font-weight:550; border:1px solid #d5dfe6; border-radius:8px;}
QPushButton:hover, QToolButton:hover {background:#f0f6f7;border-color:#94adaf;}
QToolButton {padding-right:28px;}
QToolButton::menu-button {width:23px;border-left:1px solid #d5dfe6;}
QMenu {background:white;border:1px solid #d5dfe6;padding:4px;}
QMenu::item {padding:8px 14px;}
QMenu::item:selected {background:#e4f2ef;color:#096c62;}
QPushButton:pressed {background:#e3efee;}
QPushButton:focus {border:1px solid #099387;}
QPushButton#primary {background:#096c62;color:white;border:1px solid #096c62;padding:9px 16px;font-weight:600;}
QPushButton#primary:hover {background:#07564d;}
QPushButton#tool, QPushButton#link {border:1px solid transparent;color:#096c62;padding:5px 7px;background:transparent;}
QPushButton#link {font-size:13px;font-weight:600;}
QPushButton#tool:hover,QPushButton#link:hover, QPushButton:checked {background:#e4f2ef;}
QPushButton#tool:checked {background:#d6eee9;border:1px solid #6abaae;}
QPushButton:disabled,QPushButton#primary:disabled {background:#eef1f4;color:#8596a4;border-color:#eef1f4;}
QPushButton#tool:disabled, QPushButton#link:disabled {background:transparent; color:#90a0ae;border-color:transparent;}
QFrame#choice {background:#f7f9fb;border:1px solid #e4e9ef;border-radius:9px;}
QPlainTextEdit, QLineEdit {border:1px solid #bdcdd5; border-radius:8px; background:white;
 padding:8px; font-family:"Menlo","DejaVu Sans Mono",monospace; font-size:15px;
 selection-background-color:#157769;selection-color:white;}
QPlainTextEdit:focus,QLineEdit:focus {border:1px solid #0b8175;}
QCheckBox {spacing:8px;padding:4px;}
QCheckBox::indicator:unchecked {width:13px;height:13px;background:#fff;border:1px solid #9cafbb;border-radius:4px;}
QCheckBox::indicator:unchecked:hover {border-color:#087568;}
QCheckBox::indicator:unchecked:disabled {background:#e2e8ee;border-color:#e2e8ee;}
QCheckBox:disabled {color:#738699;}
QListWidget {background:white;border:0;outline:none;}
QListWidget::item {border-radius:7px;padding:7px 4px;margin:2px 0;}
QListWidget::item:hover {background:#f0f6f7;}
QListWidget::item:selected {color:#0a6654;background:#e4f2ef;}
QSpinBox {background:white; border:1px solid #bdcdd5; border-radius:6px; padding:4px;}
QProgressBar {background:#e1e9ed;border:none;border-radius:3px;min-height:6px;max-height:6px;}
QProgressBar::chunk {background:#179584;border-radius:3px;}
QSplitter::handle {background:transparent;}
QScrollArea {border:0;}
QScrollBar:vertical {background:#f0f3f6; width:9px; border-radius:4px;}
QScrollBar::handle:vertical {background:#adbfcb; min-height:25px; border-radius:4px;}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {height:0;}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {background:transparent;}
QToolTip {color:white; background:#20364a; border:0;padding:5px;}
"""


def icon(name: str, color: str = "#375569", size: int = 18) -> QIcon:
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="{ICONS[name]}" stroke="{color}" stroke-width="1.85" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>'
    pix = QPixmap(size * 2, size * 2)
    pix.fill(Qt.GlobalColor.transparent)
    with QPainter(pix) as painter:
        QSvgRenderer(svg.encode()).render(painter)
    pix.setDevicePixelRatio(2)
    return QIcon(pix)


def text(value="", style="", wrap=False):
    w = QLabel()
    w.setTextFormat(Qt.TextFormat.PlainText)
    w.setText(value)
    w.setObjectName(style)
    w.setWordWrap(wrap)
    return w


def button(label="", pic="", slot=None, style="", tip=""):
    w = QPushButton(label)
    w.setObjectName(style)
    w.setCursor(Qt.CursorShape.PointingHandCursor)
    w.setAutoDefault(False)
    if pic:
        color = PAPER if style == "primary" else TEAL if style == "link" else "#375569"
        w.setIcon(icon(pic, color))
        w.setIconSize(QSize(18, 18))
    if not label:
        w.setFixedSize(32, 32)
    if slot:
        w.clicked.connect(slot)
    if tip:
        w.setToolTip(tip)
        w.setAccessibleName(tip)
    return w


def session_button(save, save_as, open_session) -> QToolButton:
    w = QToolButton()
    w.setText("Сохранить сессию")
    w.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    w.setIcon(icon("session"))
    w.setIconSize(QSize(18, 18))
    w.setCursor(Qt.CursorShape.PointingHandCursor)
    w.setToolTip("Сохранить снимок, рамки и правки в файл .ptts без пароля")
    w.clicked.connect(save)
    menu = QMenu(w)
    menu.addAction("Сохранить сессию как…", save_as)
    menu.addAction("Открыть сессию…", open_session)
    w.setMenu(menu)
    w.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
    return w


def box(*, style="", horizontal=False, pad=0, gap=8):
    frame = QFrame()
    frame.setObjectName(style)
    layout = QHBoxLayout(frame) if horizontal else QVBoxLayout(frame)
    if isinstance(pad, int):
        pad = (pad,) * 4
    layout.setContentsMargins(*pad)
    layout.setSpacing(gap)
    return frame, layout


def bar(*items, gap=8) -> QWidget:
    panel, layout = box(horizontal=True, gap=gap)
    for item in items:
        if item is None:
            layout.addStretch()
        else:
            layout.addWidget(item)
    return panel


class Canvas(QGraphicsView):
    """Масштабирование меняет представление, прямоугольники хранятся в пикселях фото."""

    picked = Signal(int)
    drawn = Signal(object)
    scaled = Signal(int)

    def __init__(self, *, detail=False):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setBackgroundBrush(QBrush(QColor("#f0f3f6" if detail else "#e7edf1")))
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.detail = detail
        self.fitted = True
        self.drawing = False
        self.start_pos = None
        self.overlays = []
        self.rectangles = []
        self.setMinimumSize(80, 60 if detail else 120)
        self.viewport().setAcceptDrops(False)
        self.setAcceptDrops(False)

    def photo(self, image: Image.Image | None, *, keep_view=False):
        self.scene().clear()
        self.start_pos = None
        self.rectangles = []
        self.overlays = []
        if not keep_view:
            self.fitted = True
        if image is None:
            self.setSceneRect(QRectF())
            return
        pix = QPixmap.fromImage(ImageQt(image))
        self.scene().addPixmap(pix)
        self.setSceneRect(QRectF(pix.rect()))
        if self.fitted:
            self.fit()

    def mark(self, rows: list[Row], index: int):
        for item in self.overlays:
            self.scene().removeItem(item)
        self.overlays = []
        self.rectangles = []
        for i, row in enumerate(rows):
            left, t, r, b = row.box
            area = QRectF(left, t, r - left, b - t)
            self.rectangles.append(area)
            chosen = i == index
            color = QColor("#098479" if chosen else "#52a188" if row.checked else "#67819b")
            if not chosen:
                color.setAlpha(145 if row.checked else 78)
            pen = QPen(color, 2.4 if chosen else 1)
            pen.setCosmetic(True)
            fill = QColor("#170c9e8d" if chosen else "#100c9e8d" if row.checked else "#00000000")
            item = self.scene().addRect(area, pen, QBrush(fill))
            self.overlays.append(item)
        if 0 <= index < len(rows) and not self.fitted:
            area = self.rectangles[index]
            self.ensureVisible(area, 12, 16)

    def fit(self):
        self.fitted = True
        if self.scene().items():
            self.fitInView(self.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
            self.scaled.emit(round(self.transform().m11() * 100))

    def view_state(self):
        if self.fitted or not self.scene().items():
            return None
        # При появлении полос прокрутки Qt меняет центр viewport на следующем
        # проходе разметки. Положение полос остаётся точным и после этого.
        return (
            self.transform().m11(),
            self.horizontalScrollBar().value(),
            self.verticalScrollBar().value(),
        )

    def restore_view(self, state):
        if state is None:
            self.fit()
            return
        scale, x, y = state
        self.fitted = False
        self.setTransform(QTransform.fromScale(scale, scale))
        self.horizontalScrollBar().setValue(x)
        self.verticalScrollBar().setValue(y)
        self.scaled.emit(round(scale * 100))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.fitted:
            self.fit()

    def zoom(self, factor: float):
        if not self.scene().items():
            return
        desired = self.transform().m11() * factor
        if 0.015 < desired < 36:
            self.fitted = False
            self.scale(factor, factor)
            self.scaled.emit(round(self.transform().m11() * 100))

    def wheelEvent(self, event):
        if event.modifiers() & (
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier
        ):
            self.zoom(1.2 if event.angleDelta().y() > 0 else 1 / 1.2)
            event.accept()
        else:
            super().wheelEvent(event)

    def draw_mode(self, on: bool):
        self.drawing = on
        self.setDragMode(
            QGraphicsView.DragMode.NoDrag if on else QGraphicsView.DragMode.ScrollHandDrag
        )
        if on:
            self.viewport().setCursor(Qt.CursorShape.CrossCursor)
        else:
            self.viewport().unsetCursor()
        if self.start_pos is not None:
            self.scene().removeItem(self.rubber)
            self.start_pos = None

    def mousePressEvent(self, event):
        if self.detail or event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        pt = self.mapToScene(event.position().toPoint())
        if self.drawing:
            self.start_pos = pt
            pen = QPen(QColor(TEAL), 2, Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            self.rubber = self.scene().addRect(QRectF(pt, pt), pen, QBrush(QColor("#2410a88c")))
            event.accept()
        else:
            self.press = event.position().toPoint()
            super().mousePressEvent(event)

    def area(self, point: QPointF):
        return QRectF(self.start_pos, point).normalized().intersected(self.sceneRect())

    def mouseMoveEvent(self, event):
        if self.start_pos is not None:
            self.rubber.setRect(self.area(self.mapToScene(event.position().toPoint())))
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.start_pos is not None:
            area = self.area(self.mapToScene(event.position().toPoint())).toAlignedRect()
            self.scene().removeItem(self.rubber)
            self.start_pos = None
            if area.width() >= 8 and area.height() >= 8:
                self.drawn.emit(
                    area.getCoords()[:2] + (area.x() + area.width(), area.y() + area.height())
                )
            return
        super().mouseReleaseEvent(event)
        if (
            self.detail
            or self.drawing
            or not hasattr(self, "press")
            or (self.press - event.position().toPoint()).manhattanLength() > 4
        ):
            return
        pt = self.mapToScene(event.position().toPoint())
        choices = [
            (rect.width() * rect.height(), i)
            for i, rect in enumerate(self.rectangles)
            if rect.contains(pt)
        ]
        if choices:
            self.picked.emit(min(choices)[1])
