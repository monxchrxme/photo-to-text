"""Поиск крупных штрихов и обратимые исключения для OCR. Без файлов и без Qt."""

from dataclasses import dataclass
from typing import Literal

import cv2
import numpy as np
from PIL import Image, ImageDraw

from .layout import ANALYSIS_SIZE, Box, ink_mask


@dataclass(frozen=True, eq=False)
class Mark:
    """Рамка в координатах оригинала. Отсутствие маски означает сплошную область."""

    box: Box
    kind: Literal["ink", "area", "brush"]
    mask: Image.Image | None = None

    @classmethod
    def brush(cls, points: list[tuple[int, int]], diameter: int, size: tuple[int, int]) -> "Mark":
        if not points or diameter < 1:
            raise ValueError("Для кисти нужен штрих и положительный диаметр")
        points = [(max(0, min(size[0] - 1, x)), max(0, min(size[1] - 1, y))) for x, y in points]
        radius = diameter // 2
        reach = diameter - radius
        xs, ys = zip(*points, strict=True)
        lft, top = max(0, min(xs) - radius), max(0, min(ys) - radius)
        right, bottom = min(size[0], max(xs) + reach), min(size[1], max(ys) + reach)
        stamp = Image.new("L", (right - lft, bottom - top))
        draw = ImageDraw.Draw(stamp)
        path = [(x - lft, y - top) for x, y in points]
        # Для одного щелчка и кисти в 1 пкс Pillow не закрашивает вырожденный эллипс.
        draw.point(path, 255)
        draw.line(path, 255, width=diameter, joint="curve")
        for x, y in [path[0], path[-1]]:
            draw.ellipse((x - radius, y - radius, x + reach - 1, y + reach - 1), fill=255)
        return cls((lft, top, right, bottom), "brush", stamp)

    def stencil(self) -> Image.Image | None:
        if self.mask is None:
            return None
        x, y, r, b = self.box
        if self.mask.size == (r - x, b - y):
            return self.mask
        return self.mask.resize((r - x, b - y), Image.Resampling.NEAREST)


@dataclass(frozen=True)
class Exclusions:
    items: tuple[Mark, ...] = ()
    selected: frozenset[Mark] = frozenset()

    def all(self, on: bool) -> "Exclusions":
        return Exclusions(self.items, frozenset(self.items) if on else frozenset())

    def toggle(self, mark: Mark) -> "Exclusions":
        return Exclusions(self.items, self.selected ^ {mark})

    def add(self, mark: Mark) -> "Exclusions":
        return Exclusions((*self.items, mark), self.selected | {mark})

    def remove(self, mark: Mark) -> "Exclusions":
        return Exclusions(tuple(m for m in self.items if m is not mark), self.selected - {mark})

    def render(self, original: Image.Image) -> Image.Image:
        if not self.selected:
            return original
        # Каждый пересчёт начинается с исходных пикселей, а не с предыдущей ретуши.
        result = original.copy()
        for mark in self.items:
            if mark in self.selected:
                result.paste(_paper(original, mark.box), mark.box, mark.stencil())
        return result


def _paper(image: Image.Image, box: Box) -> Image.Image:
    """По четырём углам оцениваем фон с учётом перепада освещения на листе."""
    x, y, r, b = box
    margin = min(160, max(12, round(max(image.size) / 100)))
    paper = Image.new(image.mode, (2, 2), "white")
    for i, cx in enumerate((x, r)):
        for j, cy in enumerate((y, b)):
            left, top = max(cx - margin, 0), max(0, cy - margin)
            right, bottom = min(image.width, cx + margin), min(image.height, cy + margin)
            # Не переносим содержимое исключённой области на фон.
            outside = np.ones((bottom - top, right - left), bool)
            outside[max(0, y - top) : b - top, max(0, x - left) : r - left] = False
            if outside.any():
                pixels = np.asarray(image.crop((left, top, right, bottom)))[outside]
                value = np.percentile(pixels, 80, axis=0)
                paper.putpixel((i, j), int(value) if image.mode == "L" else tuple(map(int, value)))
    return paper.resize((r - x, b - y), Image.Resampling.BILINEAR)


def _letter_size(stats: np.ndarray, page: tuple[int, int]) -> float:
    """Типичная высота печатной буквы, без точек, одиночных штрихов и склеенных слов."""
    w, h, area = stats[1:, 2:].T
    likely = (
        (h >= 6)
        & (h <= 120)
        & (w >= 0.18 * h)
        & (w <= 1.65 * h)
        & (area >= 12)
        & (area >= 0.085 * w * h)
    )
    if likely.sum() < 8:
        return max(8.0, min(32.0, max(page) / 50))
    return float(np.percentile(h[likely], 60))


def _large_shapes(stats: np.ndarray, em: float, pixels: int) -> np.ndarray:
    w, h, area = stats[:, 2:].T
    long = np.maximum(w, h)
    short = np.minimum(w, h)
    stroke = (long >= 3.8 * em) & (long > 3.5 * short)
    shape = (long >= 2.3 * em) & (short >= 1.55 * em)
    large = (shape | stroke) & (area >= 0.19 * em * em) & (area < 0.20 * pixels)
    large[0] = False
    return np.flatnonzero(large)


def _inline_rule(ink: np.ndarray, box: Box, em: float) -> bool:
    """Длинная серия знаков _ в пароле похожа на подчёркивание без текста над ним."""
    x, y, r, b = box
    if b - y > 0.52 * em:
        return False
    top = max(0, y - round(1.5 * em))
    above = ink[top:y, x:r]
    if np.count_nonzero(above.any(axis=0)) > 0.10 * (r - x):
        return False
    band = ink[top : b + round(0.65 * em)]
    gap = round(1.2 * em)
    left = band[:, max(0, x - gap) : x]
    right = band[:, r : r + gap]
    return max(np.count_nonzero(left), np.count_nonzero(right)) >= 0.08 * em**2


def _looks_like_text(component: np.ndarray, em: float) -> bool:
    # Несколько небольших петель часто означают связную надпись или слипшиеся буквы.
    contours, tree = cv2.findContours(component, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    if tree is None:
        return False
    # У надписи контур изгибается гораздо чаще, чем у стрелки, галочки или овала.
    perimeter = sum(cv2.arcLength(c, True) for c in contours)
    h, w = component.shape
    if perimeter > 4.15 * (h + w):
        return True
    # В пределах высоты одной строки оставляем только простые длинные штрихи.
    # У подчёркнутой рукописи часто одна компонента с общей нижней линией.
    _, _, width, height = cv2.boundingRect(component)
    if height < 2.1 * em:
        # У соединённых слов и пересечений с линией тетради много коротких ветвей.
        corners = sum(len(cv2.approxPolyDP(c, 0.12 * em, True)) for c in contours)
        if corners > 16:
            return True
    if height < 1.65 * em:
        thickness = np.count_nonzero(component, axis=0)
        if perimeter > 2.65 * (h + w) or thickness.max() > 0.68 * em:
            return True
    for contour, relation in zip(contours, tree[0], strict=True):
        if relation[3] < 0 or cv2.contourArea(contour) < 0.02 * em * em:
            continue
        # Маленькие петли и выступы внутри обводки — возможное касание букв.
        hull = cv2.convexHull(contour)
        if cv2.contourArea(contour) < 0.75 * em * em or cv2.arcLength(
            contour, True
        ) > 1.16 * cv2.arcLength(hull, True):
            return True
        outer = contours[relation[3]]
        if height < 2.1 * em and cv2.contourArea(outer) > 0.88 * height * width:
            return True
        if cv2.arcLength(outer, True) > 1.10 * cv2.arcLength(cv2.convexHull(outer), True):
            return True
    return False


def find_marks(page: Image.Image) -> tuple[Mark, ...]:
    """Кандидаты, заметно превосходящие обычные знаки на данном листе.

    Цветные чернила рассматриваются отдельно от чёрной печати. Для обводок
    сохраняется силуэт штриха с отверстиями, а не закрашенная рамка.
    """
    small = (
        page if page.width <= ANALYSIS_SIZE[0] and page.height <= ANALYSIS_SIZE[1] else page.copy()
    )
    small.thumbnail(ANALYSIS_SIZE)
    gray = np.asarray(small.convert("L"))
    ink = ink_mask(gray)
    ink[gray < 70] = 255
    printed = ink.copy()
    _, _, stats, _ = cv2.connectedComponentsWithStats(ink)
    em = _letter_size(stats, small.size)
    # Отделяем насыщенные синие/красные штрихи даже в местах касания печати.
    if small.mode == "L":
        color = np.zeros_like(gray, dtype=bool)
    else:
        rgb = np.asarray(small if small.mode == "RGB" else small.convert("RGB"))
        chroma = np.ptp(rgb, axis=2)
        color = (chroma >= 40) & (rgb.min(axis=2) < 195)
    layers = [ink]
    if color.any():
        colored = np.uint8(color) * 255
        ink[cv2.dilate(colored, np.ones((3, 3), np.uint8)) > 0] = 0
        layers.append(colored)

    pad = max(1, min(4, round(em * 0.095)))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (pad * 2 + 1,) * 2)
    sx, sy = page.width / small.width, page.height / small.height
    found = []
    for layer in layers:
        _, labels, stats, _ = cv2.connectedComponentsWithStats(layer)
        for k in _large_shapes(stats, em, gray.size):
            x, y, w, h, area = map(int, stats[k])
            if (w > small.width * 0.94 and h > small.height * 0.8) or (
                min(w, h) > em and area > 0.72 * w * h
            ):
                continue
            if _inline_rule(printed, (x, y, x + w, y + h), em):
                continue
            left, top = max(0, x - pad), max(0, y - pad)
            right, bottom = min(small.width, x + w + pad), min(small.height, y + h + pad)
            region = np.s_[top:bottom, left:right]
            pixels = labels[region] == k
            component = np.uint8(pixels) * 255
            if _looks_like_text(component, em):
                continue
            mask = cv2.dilate(component, kernel)
            # Убираем ореол от JPEG, не захватывая соседние посторонние штрихи.
            protected = (printed[region] > 0) | color[region]
            mask[protected & ~pixels] = 0
            bounds = (round(left * sx), round(top * sy), round(right * sx), round(bottom * sy))
            found.append(Mark(bounds, "ink", Image.fromarray(mask)))
    return tuple(sorted(found, key=lambda m: (m.box[1], m.box[0])))
