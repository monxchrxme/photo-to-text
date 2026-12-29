"""Интерактивная разметка исключений в системе координат исходного снимка."""

from PIL import Image
from PIL.ImageQt import ImageQt
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QPainterPath, QPen, QPixmap, QTransform
from PySide6.QtWidgets import QGraphicsItem

from .marks import Exclusions, Mark
from .widgets import Canvas

EXCLUDED = "#c25018"
SUGGESTED = "#176cab"


class MarkCanvas(Canvas):
    painted = Signal(object)

    def __init__(self):
        super().__init__()
        self.brushing = False
        self.diameter = 15
        self.path_item = None
        self.tip = None

    def show_marks(self, state: Exclusions):
        for item in self.overlays:
            self.scene().removeItem(item)
        self.overlays = []
        self.rectangles = []
        for i, mark in enumerate(state.items):
            x, y, r, b = mark.box
            area = QRectF(x, y, r - x, b - y)
            self.rectangles.append(area)
            chosen = mark in state.selected
            color = QColor(EXCLUDED if chosen else SUGGESTED)
            pen = QPen(color, 1.5, Qt.PenStyle.SolidLine if chosen else Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            rect = self.scene().addRect(area, pen)
            self.overlays.append(rect)
            if chosen:
                if mark.mask is None:
                    rect.setBrush(QBrush(QColor("#55f17a31")))
                else:
                    overlay = Image.new("RGBA", mark.mask.size, "#ff751f")
                    overlay.putalpha(mark.mask)
                    item = self.scene().addPixmap(QPixmap.fromImage(ImageQt(overlay)))
                    item.setPos(x, y)
                    item.setTransform(
                        QTransform.fromScale(
                            area.width() / overlay.width, area.height() / overlay.height
                        )
                    )
                    item.setOpacity(0.78)
                    self.overlays.append(item)
            # Метки остаются читаемыми при любом масштабе.
            label = self.scene().addSimpleText(str(i + 1))
            font = label.font()
            font.setBold(True)
            font.setPixelSize(11)
            label.setFont(font)
            label.setBrush(QBrush(QColor("white")))
            label.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
            tag = self.scene().addRect(
                label.boundingRect().adjusted(-4, -2, 4, 2), QPen(Qt.PenStyle.NoPen), QBrush(color)
            )
            tag.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
            tag.setPos(x, y)
            label.setPos(x, y)
            tag.setZValue(2)
            label.setZValue(3)
            self.overlays.extend([tag, label])

    def set_tool(self, tool: str):
        if self.tip is not None:
            self.scene().removeItem(self.tip)
            self.tip = None
        if self.path_item is not None:
            self.scene().removeItem(self.path_item)
            self.path_item = None
        self.brushing = tool == "brush"
        self.draw_mode(tool != "pick")
        self.setMouseTracking(self.brushing)
        if self.brushing:
            pen = QPen(QColor(EXCLUDED), 1)
            pen.setCosmetic(True)
            self.tip = self.scene().addEllipse(QRectF(), pen, QBrush(QColor("#55ff751f")))
            self.tip.setZValue(6)
            self.tip.hide()

    def leaveEvent(self, event):
        if self.tip is not None:
            self.tip.hide()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if not self.brushing or event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        point = self.mapToScene(event.position().toPoint())
        if self.sceneRect().contains(point):
            self.points = [point.toPoint().toTuple()]
            self.path = QPainterPath(point)
            pen = QPen(QColor("#bdff751f"), self.diameter)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            self.path_item = self.scene().addPath(self.path, pen)
            self.path_item.setZValue(5)
        event.accept()

    def mouseMoveEvent(self, event):
        point = self.mapToScene(event.position().toPoint())
        if self.tip is not None:
            radius = self.diameter / 2
            self.tip.setRect(point.x() - radius, point.y() - radius, self.diameter, self.diameter)
            self.tip.setVisible(self.sceneRect().contains(point))
        if self.path_item is None:
            return super().mouseMoveEvent(event)
        self.path.lineTo(point)
        self.path_item.setPath(self.path)
        self.points.append(point.toPoint().toTuple())

    def mouseReleaseEvent(self, event):
        if self.path_item is None:
            return super().mouseReleaseEvent(event)
        self.scene().removeItem(self.path_item)
        self.path_item = None
        point = self.mapToScene(event.position().toPoint())
        self.points.append(point.toPoint().toTuple())
        size = self.sceneRect().size().toSize().toTuple()
        self.painted.emit(Mark.brush(self.points, self.diameter, size))
