"""Локальная сессия сверки. Один ZIP с JSON и PNG без путей к исходным файлам."""

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from zipfile import ZIP_STORED, BadZipFile, ZipFile

from PIL import Image

from .document import Page
from .layout import Box
from .marks import Exclusions, Mark
from .review import MAX_PIXELS, NAMES, Row, check_photo_size
from .storage import atomic_writer

SUFFIX = ".ptts"
VERSION = 1
MAX_FILE = 256 * 1024**2
MAX_JSON = 8 * 1024**2
MAX_ITEMS = 10_000

# Масштаб и смещения полос прокрутки. None означает подгонку под панель.
type Viewport = tuple[float, int, int] | None


@dataclass(frozen=True)
class ViewState:
    selection: tuple[int, int] = (0, 0)
    columns: tuple[int, int] = (650, 540)
    left: tuple[int, int] = (352, 216)
    right: tuple[int, int, int] = (118, 270, 143)
    folded: bool = False
    expanded: bool = False
    show_input: bool = False
    photo: Viewport = None
    detail: Viewport = None


@dataclass(frozen=True)
class Session:
    page: Page
    index: int
    models: tuple[str, ...]
    view: ViewState = ViewState()


class SessionError(ValueError):
    """Безопасное для показа сообщение без текста и путей из файла."""


def _require(condition: bool) -> None:
    if not condition:
        raise SessionError("Нарушена структура сессии. Проверьте файл или выберите другую копию.")


def _numbers(values, count: int) -> tuple[int, ...]:
    _require(isinstance(values, list) and len(values) == count)
    _require(all(type(v) is int and 0 <= v <= 10_000_000 for v in values))
    return tuple(values)


def _box(values, size: tuple[int, int]) -> Box:
    x, y, r, b = _numbers(values, 4)
    _require(x < r <= size[0] and y < b <= size[1])
    return x, y, r, b


def _flag(value) -> bool:
    _require(type(value) is bool)
    return value


def _viewport(value) -> Viewport:
    if value is None:
        return None
    _require(isinstance(value, list) and len(value) == 3)
    scale, x, y = value
    _require(type(scale) in (float, int) and 0.015 <= scale <= 36)
    _require(all(type(n) is int and 0 <= n < 2**31 for n in (x, y)))
    return scale, x, y


def _view(data: dict) -> ViewState:
    return ViewState(
        selection=_numbers(data["selection"], 2),
        columns=_numbers(data["columns"], 2),
        left=_numbers(data["left"], 2),
        right=_numbers(data["right"], 3),
        folded=_flag(data["folded"]),
        expanded=_flag(data["expanded"]),
        show_input=_flag(data["show_input"]),
        photo=_viewport(data["photo"]),
        detail=_viewport(data["detail"]),
    )


def _models(keys) -> tuple[str, ...]:
    _require(isinstance(keys, list) and len(keys) == len(set(keys)) and set(keys) <= NAMES.keys())
    return tuple(keys)


def _row(data: dict, size: tuple[int, int]) -> Row:
    answers = data["answers"]
    errors = set(_models(data["errors"]))
    _require(isinstance(answers, dict) and answers.keys() <= NAMES.keys() - errors)
    for value in (data["text"], *answers.values()):
        _require(isinstance(value, str))
        value.encode("utf-8")  # JSON допускает одиночные суррогаты, редактор — нет.
    return Row(
        _box(data["box"], size),
        answers=answers,
        errors=errors,
        text=data["text"],
        manual=_flag(data["manual"]),
        checked=_flag(data["checked"]),
        fixed=_flag(data["fixed"]),
    )


def _check_limits(data: dict) -> None:
    for key in ("rows", "removed", "marks"):
        _require(isinstance(data[key], list) and len(data[key]) <= MAX_ITEMS)
    index = data["index"]
    _require(
        type(index) is int and (0 <= index < len(data["rows"]) if data["rows"] else index == -1)
    )
    # Ограничиваем и суммарный размер масок после масштабирования к оригиналу.
    area = 0
    for entry in data["marks"]:
        x, y, r, b = entry["box"]
        _require(all(type(v) is int for v in (x, y, r, b)) and 0 <= x < r and 0 <= y < b)
        area += (r - x) * (b - y)
    _require(area <= MAX_PIXELS * 4)


def _manifest(session: Session) -> bytes:
    page = session.page
    data = {
        "version": VERSION,
        "index": session.index,
        "models": session.models,
        "view": asdict(session.view),
        "rows": [
            {
                "box": row.box,
                "answers": row.answers,
                "errors": sorted(row.errors),
                "text": row.text,
                "manual": row.manual,
                "checked": row.checked,
                "fixed": row.fixed,
            }
            for row in page.rows
        ],
        "removed": list(page.removed),
        "marks": [
            {"box": m.box, "kind": m.kind, "selected": m in page.exclusions.selected}
            for m in page.exclusions.items
        ],
    }
    _check_limits(data)
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
    _require(len(payload) <= MAX_JSON)
    return payload


def _write_png(archive: ZipFile, name: str, image: Image.Image) -> None:
    with archive.open(name, "w") as stream:
        image.save(stream, "PNG", compress_level=1, exif=b"", icc_profile=None)


def save_session(path: Path, session: Session) -> None:
    """Сохраняем исходные пиксели и маски. Рабочая копия восстанавливается из них."""
    if path.suffix.lower() != SUFFIX:
        raise SessionError(f"Нужно расширение {SUFFIX}")
    page = session.page
    check_photo_size(page.original.size)
    payload = _manifest(session)
    with atomic_writer(path) as output:
        with ZipFile(output, "w") as archive:
            archive.writestr("session.json", payload)
            _write_png(archive, "original.png", page.original)
            for i, mark in enumerate(page.exclusions.items):
                if mark.mask is not None:
                    _write_png(archive, f"masks/{i}.png", mark.mask)
        if output.tell() > MAX_FILE:
            raise SessionError("Сессия превышает 256 МиБ. Предыдущий файл сохранён без изменений.")


def _read_png(archive: ZipFile, name: str, bounds: tuple[int, int] | None = None) -> Image.Image:
    with archive.open(name) as stream, Image.open(stream, formats=("PNG",)) as image:
        if bounds is None:
            check_photo_size(image.size)
            _require(image.mode in ("RGB", "L"))
        else:
            _require(image.mode == "L" and image.width <= bounds[0] and image.height <= bounds[1])
        _require(not image.is_animated)
        image.load()
        image.info.clear()
        return image.copy()


def _restore(archive: ZipFile) -> Session:
    # Читаем только известные имена в памяти. Содержимое архива на диск не извлекается.
    files = archive.infolist()
    _require(len(files) <= MAX_ITEMS + 2 and len(files) == len(set(archive.namelist())))
    _require(all(f.compress_type == ZIP_STORED and f.file_size == f.compress_size for f in files))
    _require(sum(f.file_size for f in files) <= MAX_FILE)
    _require(archive.getinfo("session.json").file_size <= MAX_JSON)
    data = json.loads(archive.read("session.json").decode("utf-8"))
    if type(data["version"]) is not int or data["version"] != VERSION:
        raise SessionError("Версия сессии не поддерживается этой версией приложения.")
    _check_limits(data)
    masks = {f"masks/{i}.png" for i, mark in enumerate(data["marks"]) if mark["kind"] != "area"}
    _require(set(archive.namelist()) == {"session.json", "original.png", *masks})
    models, view = _models(data["models"]), _view(data["view"])
    original = _read_png(archive, "original.png")
    rows = [_row(row, original.size) for row in data["rows"]]
    removed = tuple(_box(box, original.size) for box in data["removed"])
    items, selected = [], set()
    for i, entry in enumerate(data["marks"]):
        x, y, r, b = box = _box(entry["box"], original.size)
        kind = entry["kind"]
        _require(kind in ("area", "ink", "brush"))
        mask = None if kind == "area" else _read_png(archive, f"masks/{i}.png", (r - x, b - y))
        mark = Mark(box, kind, mask)
        items.append(mark)
        if _flag(entry["selected"]):
            selected.add(mark)
    exclusions = Exclusions(tuple(items), frozenset(selected))
    page = Page(original, exclusions=exclusions, rows=rows, removed=removed)
    return Session(page, data["index"], models, view)


def load_session(path: Path) -> Session:
    try:
        if not path.is_file() or path.stat().st_size > MAX_FILE:
            raise SessionError("Выберите доступный файл сессии размером до 256 МиБ.")
        with ZipFile(path) as archive:
            return _restore(archive)
    except SessionError:
        raise
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        BadZipFile,
        RuntimeError,
        OverflowError,
        EOFError,
        SyntaxError,
        Image.DecompressionBombError,
    ) as exc:
        raise SessionError(
            "Не удалось прочитать сессию. Проверьте доступ к файлу и его содержимое."
        ) from exc
