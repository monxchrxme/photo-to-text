"""Сегментация одноколоночной страницы. Все рамки в координатах исходного фото."""

import cv2
import numpy as np
from PIL import Image

type Box = tuple[int, int, int, int]
ANALYSIS_SIZE = (1500, 3200)


def ink_mask(gray: np.ndarray, offset: int = 22) -> np.ndarray:
    return cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 31, offset
    )


def line_boxes(page: Image.Image) -> list[Box]:
    """Простая горизонтальная проекция. Число и координаты строк алгоритму не передаются."""
    mask = ink_mask(np.asarray(page), offset=25)
    return mask_boxes(mask)


def mask_boxes(mask: np.ndarray) -> list[Box]:
    height, width = mask.shape
    ink = (np.count_nonzero(mask, axis=1) >= 5).astype(np.uint8)
    bands = cv2.morphologyEx(ink[:, None], cv2.MORPH_CLOSE, np.ones((11, 1), np.uint8))
    edges = np.flatnonzero(np.diff(np.r_[0, bands.ravel(), 0]))
    rows = []
    for top, bottom in edges.reshape(-1, 2):
        if bottom - top < 8:
            continue
        x = np.where(mask[top:bottom])[1]
        rows.append(
            (
                max(0, int(x.min()) - 8),
                max(0, int(top) - 7),
                min(width, int(x.max()) + 9),
                min(height, int(bottom) + 7),
            )
        )
    return rows


def detect(page: Image.Image, reserved: tuple[Box, ...] = ()) -> list[Box]:
    # Масштабируем только копию для поиска полос. OCR получает полное разрешение.
    gray = page.convert("L")
    gray.thumbnail(ANALYSIS_SIZE)
    sx, sy = page.width / gray.width, page.height / gray.height
    mask = ink_mask(np.asarray(gray))
    # Длинные кромки листа и точечный шум не должны склеивать соседние строки.
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    keep = (
        (stats[:, cv2.CC_STAT_AREA] >= 3)
        & (stats[:, cv2.CC_STAT_WIDTH] < gray.width * 0.8)
        & (stats[:, cv2.CC_STAT_HEIGHT] < max(120, gray.height * 0.25))
    )
    keep[0] = False
    mask[~keep[labels]] = 0
    # Ручные и удалённые строки одноколоночного списка не ищем повторно.
    for _, top, _, bottom in reserved:
        mask[round(top / sy) : round(bottom / sy)] = 0
    return [
        (round(left * sx), round(t * sy), round(r * sx), round(b * sy))
        for left, t, r, b in mask_boxes(mask)
    ]
