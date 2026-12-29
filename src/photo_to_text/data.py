"""Два контролируемых источника разметки. Пользовательских файлов здесь нет."""

import io
import random
import shutil
import string
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import permutations
from pathlib import Path
from tempfile import TemporaryFile
from zipfile import ZipFile

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .assets import PARTS, check


@dataclass(frozen=True)
class Sample:
    group: str
    expected: str
    images: tuple[Image.Image, ...]


ROLES = ("site", "login", "password")
ORDERS = tuple(permutations(ROLES))
LABELS = {
    "site": ("сайт", "site"),
    "login": ("логин", "user"),
    "password": ("пароль", "pass"),
}
FONTS = (
    ("/System/Library/Fonts/Supplemental/Arial.ttf", "DejaVuSans.ttf"),
    ("/System/Library/Fonts/Supplemental/Times New Roman.ttf", "DejaVuSerif.ttf"),
    ("/System/Library/Fonts/Menlo.ttc", "DejaVuSansMono.ttf"),
)


def fonts() -> list[str]:
    return [mac if Path(mac).is_file() else other for mac, other in FONTS]


def record(i: int, rng: random.Random) -> tuple[str, list[tuple[str, str, str]]]:
    """Распределение порядков сбалансировано в каждом блоке из шести строк."""
    suffix = rng.randrange(10, 1000)
    site = rng.choice(("mail.test", "Клуб", "Notes", "почта.test", "Архив", "docs.test"))
    login = rng.choice(("user_", "лиса", "a.ivanov", "demo-", "Саша_")) + str(suffix)
    if rng.random() < 0.3:
        login += "@example.test"
    alphabet = string.ascii_letters + string.digits + "_-!@#$%&*+?.,:[]"
    token = "".join(rng.choices(alphabet, k=rng.randint(9, 15)))
    if i % 4 == 0:
        token = token[:3] + rng.choice(("O0I1l", "B8S5", "rnM", "zZ2")) + token[5:]
    if i % 5 == 0:
        token = token[:2] + rng.choice(("яЮ", "Жё", "Ра", "Зб")) + token[4:]
    values = dict(zip(ROLES, (site, login, token), strict=True))
    fields = []
    for key in ORDERS[i % 6]:
        prefix = rng.choice(LABELS[key]) + ": " if rng.random() < 0.45 else ""
        fields.append((key, prefix, values[key]))
    return rng.choice((" / ", " | ", " — ", "  ")), fields


def degrade(image: Image.Image, rng: np.random.Generator) -> Image.Image:
    """Парный вариант того же листа с тенью, небольшим наклоном, размытием и JPEG."""
    h, w = image.height, image.width
    matrix = cv2.getRotationMatrix2D((w / 2, h / 2), rng.uniform(-0.3, 0.3), 1.0)
    gray = cv2.warpAffine(np.array(image), matrix, (w, h), borderValue=250)
    shadow = np.linspace(rng.uniform(0.52, 0.8), 1.0, w)
    gray = cv2.GaussianBlur(gray, (7, 7), rng.uniform(0.7, 1.5))
    gray = np.clip(gray * shadow + rng.normal(0, 6, (h, w)), 0, 255).astype(np.uint8)
    _, jpg = cv2.imencode(".jpg", gray, [cv2.IMWRITE_JPEG_QUALITY, 55])
    return Image.fromarray(cv2.imdecode(jpg, cv2.IMREAD_GRAYSCALE))


def line_boxes(page: Image.Image) -> list[tuple[int, int, int, int]]:
    """Простая горизонтальная проекция. Число и координаты строк алгоритму не передаются."""
    mask = cv2.adaptiveThreshold(
        np.array(page), 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 31, 25
    )
    return mask_boxes(mask)


def mask_boxes(mask: np.ndarray) -> list[tuple[int, int, int, int]]:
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


def segment(page: Image.Image) -> tuple[Image.Image, ...]:
    return tuple(page.crop(box) for box in line_boxes(page))


@dataclass(frozen=True)
class Sheet:
    mode: str
    image: Image.Image
    text: str
    boxes: list[tuple[str, str, tuple[int, int, int, int]]]


def sheets(size: int, seed: int, notes: Iterator[Sample] | None = None) -> Iterator[Sheet]:
    rng = random.Random(seed)
    noise = np.random.default_rng(seed)
    families = fonts()
    marked = set(random.Random(seed + 1).sample(range(size), (size + 1) // 2)) if notes else set()
    for start in range(0, size, 6):
        lines, boxes = [], []
        canvas = Image.new("L", (3000, 64 * min(6, size - start) + 32), 250)
        draw = ImageDraw.Draw(canvas)
        width = 0
        for i in range(start, min(start + 6, size)):
            y = (i - start) * 64 + 48
            font = ImageFont.truetype(families[(start // 6 + i) % 3], 30)
            sep, elements = record(i, rng)
            line = f"{i + 1}. "
            for j, (role, label, value) in enumerate(elements):
                line += (sep if j else "") + label
                left = 22 + round(draw.textlength(line, font=font))
                line += value
                right = 22 + round(draw.textlength(line, font=font))
                boxes.append((role, value, (left - 3, y - 25, right + 3, y + 25)))
            draw.text((22, y), line, font=font, fill=18, anchor="lm")
            end = 22 + round(draw.textlength(line, font=font))
            if i in marked and notes is not None:
                # Добавляем реальный фрагмент рукописи без перекрытия печатного текста.
                note = next(notes)
                patch = note.images[0].convert("L")
                w = min(600, max(1, round(38 * patch.width / patch.height)))
                patch = patch.resize((w, 38), Image.Resampling.LANCZOS)
                left = end + 16
                canvas.paste(patch, (left, y - 19))
                end = left + w
                boxes.append(("note", note.expected, (left - 3, y - 25, end + 3, y + 25)))
                line += " " + note.expected
            width = max(width, end + 26)
            lines.append(line)
        if width > canvas.width:
            raise ValueError("Строка не поместилась в шаблон")
        clean = canvas.crop((0, 0, width, canvas.height))
        for mode, page in (("clean", clean), ("photo", degrade(clean, noise))):
            yield Sheet(mode, page, "\n".join(lines), boxes)


def synthetic(
    size: int,
    seed: int,
    *,
    pages: bool = True,
    fields: bool = True,
    notes: Iterator[Sample] | None = None,
) -> Iterator[Sample]:
    for sheet in sheets(size, seed, notes):
        for role, value, box in sheet.boxes:
            if fields or role == "note":
                yield Sample(f"{sheet.mode}/{role}", value, (sheet.image.crop(box),))
        if pages:
            yield Sample(f"{sheet.mode}/page", sheet.text, segment(sheet.image))


def preview(seed: int) -> Image.Image:
    """Эталонные рамки на первой странице и те же строки после искажений."""
    clean, photo = sheets(6, seed)
    colors = {"site": "#007563", "login": "#3156B3", "password": "#AD402E"}
    w, h = clean.image.size
    result = Image.new("RGB", (w + 48, 2 * h + 180), "#172535")
    draw = ImageDraw.Draw(result)
    font = ImageFont.truetype(fonts()[0], 24)
    draw.text((24, 21), "01    Эталонная разметка", fill="white", font=font)
    for i, (role, title) in enumerate(zip(ROLES, ("Сайт", "Логин", "Пароль"), strict=True)):
        x = w - 404 + 142 * i
        draw.rounded_rectangle((x, 14, x + 132, 55), radius=6, fill=colors[role])
        draw.text((x + 66, 34), title, font=font, anchor="mm", fill="white")
    result.paste(clean.image, (24, 72))
    for role, _, (x0, y0, x1, y1) in clean.boxes:
        draw.rounded_rectangle(
            (24 + x0, 72 + y0, 24 + x1, 72 + y1), radius=5, outline=colors[role], width=2
        )
    draw.text((24, h + 98), "02    Имитация снимка", fill="white", font=font)
    result.paste(photo.image, (24, h + 156))
    return result


def handwritten(size: int, seed: int) -> Iterator[Sample]:
    root = check("chd")
    # Только публичные данные. Разреженный файл сохраняет смещения каталога ZIP.
    with TemporaryFile(dir=root) as sparse:
        for name, (offset, _, _) in PARTS.items():
            sparse.seek(offset)
            with (root / name).open("rb") as f:
                shutil.copyfileobj(f, sparse)
        with ZipFile(sparse) as archive:
            labels = archive.read("test.tsv").decode("utf-8").splitlines()
            if size > len(labels):
                raise ValueError(f"В test.tsv всего {len(labels)} примеров")
            random.Random(seed).shuffle(labels)
            for label in labels[:size]:
                filename, text = label.split("\t", 1)
                with Image.open(io.BytesIO(archive.read("test/" + filename))) as image:
                    yield Sample("chd/handwriting", text, (image.convert("RGB"),))


def flatten(image: Image.Image) -> Image.Image:
    gray = np.asarray(image.convert("L"))
    background = cv2.GaussianBlur(gray, (0, 0), 12)
    return Image.fromarray(cv2.divide(gray, np.maximum(background, 1), scale=230))
