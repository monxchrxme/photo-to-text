"""Парный эксперимент с крупными пометками на синтетических списках."""

import random
from collections.abc import Iterator

import numpy as np
from PIL import Image, ImageDraw

from .data import Sample, Sheet, degrade, sheets
from .layout import detect
from .marks import Exclusions, find_marks


def annotate(sheet: Sheet, seed: int, *, join_rows: bool = False) -> Image.Image:
    """Рисуем от руки по шаблонам. Координаты печати используются только генератором."""
    rng = random.Random(seed)
    page = Image.new("RGB", (sheet.image.width + 140, sheet.image.height), (250,) * 3)
    page.paste(sheet.image)
    draw = ImageDraw.Draw(page)
    for i, (_, _, (_, top, right, bottom)) in enumerate(sheet.boxes[2::3]):
        y = (top + bottom) // 2
        x = right + rng.randint(10, 23)
        ink = rng.choice(("#293abe", "#ac2739", "#222125"))
        width = rng.randint(3, 5)
        kind = (i + seed) % 6
        if kind == 0:
            points = [(x, y - 1), (x + 16, y + 18), (x + 37, y - 6), (x + 60, y - 23)]
        elif kind == 1:
            points = [(x, y), (x + 86, y - 6), (x + 103, y - 5)]
            draw.line([(x + 20, y - 16), (x, y), (x + 23, y + 17)], fill=ink, width=width)
        elif kind == 2:
            left = sheet.boxes[i * 3 + 2][2][0]
            points = [(left, y + 22), (left + 34, y + 19), (right - 8, y + 20), (right + 7, y + 18)]
        elif kind == 3:
            left = sheet.boxes[i * 3 + 2][2][0]
            region = (left - 6, y - 23, right + 6, y + 23)
            if seed % 3 == 1:
                # Трудный случай — чёрный штрих может примыкать к буквам.
                draw.ellipse(region, outline="#222125", width=width)
            else:
                draw.rounded_rectangle(region, radius=18, outline=ink, width=width)
            continue
        elif kind == 4:
            points = [(x, y - 19), (x + 49, y + 19)]
            draw.line([(x + 42, y - 22), (x + 3, y + 21)], fill=ink, width=width)
        else:
            points = [
                (x, y + 6),
                (x + 18, y - 8),
                (x + 40, y + 7),
                (x + 69, y - 10),
                (x + 95, y + 5),
            ]
        draw.line(points, fill=ink, width=width, joint="curve")
    if join_rows and len(sheet.boxes) >= 6:
        # Скобка пересекает межстрочный промежуток, но не закрывает сами символы.
        x = page.width - 12
        draw.line([(x - 12, 31), (x, 31), (x - 4, 120), (x - 15, 120)], fill="#353038", width=6)
    return page


def marked_pages(size: int, seed: int) -> Iterator[Sample]:
    """Ровно те же варианты порчи и тот же поиск строк, что для каждого сравниваемого входа."""
    for i, sheet in enumerate(s for s in sheets(size, seed) if s.mode == "clean"):
        marked = annotate(sheet, seed + i, join_rows=i % 2 == 1)
        clean = Image.new("RGB", marked.size, (250,) * 3)
        clean.paste(sheet.image)
        for mode in ("clean", "photo"):
            base, source = clean, marked
            if mode == "photo":
                base, source = (
                    degrade(p.convert("L"), np.random.default_rng(seed + i))
                    for p in (clean, marked)
                )
            filtered = Exclusions(find_marks(source)).all(True).render(source)
            for label, page in (("base", base), ("marked", source), ("filtered", filtered)):
                row_images = tuple(page.crop(box) for box in detect(page))
                yield Sample(f"{mode}/{label}/page", sheet.text, row_images)
