"""Строки документа, геометрия оригинала и посимвольная сверка без привязки к Qt."""

import html
import platform
import sys
import unicodedata
from dataclasses import dataclass, field
from importlib.util import find_spec
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps
from rapidfuzz.distance import Levenshtein

from .assets import MODELS, ROOT
from .data import mask_boxes

Box = tuple[int, int, int, int]

NAMES = {
    "vl": "PaddleOCR-VL",
    "apple": "Apple Vision",
    "v6-ru": "PP-OCRv6 Cyrillic",
    "v6": "PP-OCRv6 Medium",
    "v5": "PP-OCRv5 eslav",
    "trocr": "TrOCR RU",
}
FORMATS = ("JPEG", "PNG", "WEBP", "HEIF", "TIFF", "BMP")
EXTENSIONS = "*.jpg *.jpeg *.png *.heic *.heif *.webp *.tif *.tiff *.bmp"


def unavailable(name: str) -> str:
    if name == "apple":
        if sys.platform != "darwin" or not find_spec("Vision"):
            return "Требуются macOS и --extra apple"
        return ""
    if name == "vl" and (platform.machine() != "arm64" or sys.platform != "darwin"):
        return "Требуется Mac с Apple Silicon"
    if name == "vl" and not find_spec("mlx_vlm"):
        return "Установите --extra vl"
    if name == "trocr" and not (find_spec("torch") and find_spec("transformers")):
        return "Установите --extra htr"
    if not all((ROOT / "models" / name / f).is_file() for f in MODELS[name]["files"]):
        return f"Нужны веса · photo-text fetch {name}"
    return ""


def open_photo(path: Path) -> Image.Image:
    from pillow_heif import register_heif_opener

    register_heif_opener()
    if not path.is_file():
        raise ValueError("Выберите локальный файл")
    with Image.open(path, formats=FORMATS) as image:
        if image.width * image.height > 55_000_000 or min(image.size) < 8:
            raise ValueError("Неподходящий размер")
        image = ImageOps.exif_transpose(image)
        if "A" in image.getbands() or "transparency" in image.info:
            rgba = image.convert("RGBA")
            image = Image.new("RGB", rgba.size, "white")
            image.paste(rgba, mask=rgba.getchannel("A"))
        result = image.convert("RGB")
        result.info.clear()
        return result


def detect(page: Image.Image) -> list[Box]:
    # Масштабируем только рабочую копию для поиска полос. OCR получает исходные пиксели.
    gray = page.convert("L")
    gray.thumbnail((1500, 3200))
    sx, sy = page.width / gray.width, page.height / gray.height
    mask = cv2.adaptiveThreshold(
        np.asarray(gray), 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 31, 22
    )
    # Длинные кромки листа и точечный шум не должны склеивать соседние строки.
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    keep = (
        (stats[:, cv2.CC_STAT_AREA] >= 3)
        & (stats[:, cv2.CC_STAT_WIDTH] < gray.width * 0.8)
        & (stats[:, cv2.CC_STAT_HEIGHT] < max(120, gray.height * 0.25))
    )
    keep[0] = False
    mask[~keep[labels]] = 0
    return [
        (round(left * sx), round(t * sy), round(r * sx), round(b * sy))
        for left, t, r, b in mask_boxes(mask)
    ]


@dataclass(eq=False)
class Row:
    box: Box
    answers: dict[str, str] = field(default_factory=dict)
    errors: set[str] = field(default_factory=set)
    text: str = ""
    manual: bool = False
    checked: bool = False

    def suggest(self, names) -> None:
        if not self.manual and not self.checked:
            self.text = next((self.answers[m] for m in names if self.answers.get(m)), self.text)

    def receive(self, name: str, answer: str | None, names=NAMES) -> None:
        if answer is None:
            self.errors.add(name)
        else:
            self.answers[name] = answer
            self.errors.discard(name)
            self.suggest(names)

    def edit(self, text: str) -> None:
        self.text = text
        self.manual = True
        self.checked = False

    def move(self, box: Box) -> None:
        self.box = box
        self.answers.clear()
        self.errors.clear()
        if not self.manual and not self.checked:
            self.text = ""
        self.manual |= self.checked
        self.checked = False


def highlight(reference: str, variant: str) -> str:
    """Выделяем несовпадающие знаки. Разметка из OCR всегда остаётся текстом."""
    pieces = []
    for tag, _, _, start, stop in Levenshtein.opcodes(reference, variant):
        value = html.escape(variant[start:stop])
        if tag != "equal":
            value = value.replace(" ", "·") or "∅"
            value = f'<span style="background-color:#ffe3b4;color:#753500;">{value}</span>'
        pieces.append(value)
    return '<span style="white-space:pre-wrap">' + "".join(pieces) + "</span>"


def character_hint(text: str, position_utf16: int) -> str:
    if not text:
        return "Введите текст или выберите вариант модели"
    # Позиция QTextCursor считается в кодовых единицах UTF-16.
    name = text.encode("utf-16-le")[: 2 * position_utf16].decode("utf-16-le", errors="ignore")
    idx = min(len(name), len(text) - 1)
    char = text[idx]
    kind = unicodedata.name(char, "")
    script = "кириллица" if "CYRILLIC" in kind else "латиница" if "LATIN" in kind else ""
    symbol = {" ": "пробел", "\n": "перенос", "\t": "табуляция"}.get(char, char)
    return "  ·  ".join(
        s for s in (f"{idx + 1}/{len(text)}", symbol, f"U+{ord(char):04X}", script) if s
    )
