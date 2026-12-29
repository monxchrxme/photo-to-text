"""Состояние открытого листа. Исходник используется для сверки, рабочая копия — для OCR."""

from PIL import Image, ImageChops

from .layout import Box, detect
from .marks import Exclusions, find_marks
from .review import Row


def _position(row: Row) -> tuple[int, int]:
    x, y, _, bottom = row.box
    return y + bottom, x


def _changed(before: Image.Image, after: Image.Image, box: Box, regions: set[Box]) -> bool:
    # Не сбрасываем сверку, если изменилась только пустота внутри контура обводки.
    for left, top, right, bottom in regions:
        x, y = max(left, box[0]), max(top, box[1])
        r, b = min(right, box[2]), min(bottom, box[3])
        if x < r and y < b:
            area = x, y, r, b
            if ImageChops.difference(before.crop(area), after.crop(area)).getbbox():
                return True
    return False


class Page:
    def __init__(
        self,
        original: Image.Image,
        *,
        exclude_all: bool = False,
        exclusions: Exclusions | None = None,
        rows: list[Row] | None = None,
        removed: tuple[Box, ...] = (),
    ):
        self.original = original
        # При открытии сессии даже пустой список рамок — осознанное состояние.
        if exclusions is None:
            exclusions = Exclusions(find_marks(original)).all(exclude_all)
        self.exclusions = exclusions
        self.working = self.exclusions.render(original)
        self.rows = [Row(box) for box in detect(self.working)] if rows is None else rows
        self._removed = set(removed)

    @property
    def removed(self) -> tuple[Box, ...]:
        """Удалённые и перемещённые рамки, которые нельзя находить заново."""
        return tuple(sorted(self._removed))

    def set_box(self, box: Box, row: Row | None = None) -> Row:
        if row is None:
            row = Row(box, fixed=True)
            self.rows.append(row)
        else:
            self._removed.add(row.box)
            row.move(box)
        self.rows.sort(key=_position)
        return row

    def remove(self, row: Row) -> None:
        self.rows.remove(row)
        self._removed.add(row.box)

    def apply(self, exclusions: Exclusions) -> None:
        """Пересегментируем свободные участки и сбрасываем только устаревшие ответы."""
        regions = {m.box for m in self.exclusions.selected ^ exclusions.selected}
        if not regions:
            self.exclusions = exclusions
            return
        prepared = exclusions.render(self.original)
        # Вручную созданная рамка, правка и подтверждение закрепляют строку.
        fixed = [row for row in self.rows if row.fixed or row.manual or row.checked]
        reserved = (*self._removed, *(row.box for row in fixed))
        previous = {row.box: row for row in self.rows}
        existing = set(self.rows)
        rows = fixed.copy()
        for box in detect(prepared, reserved):
            rows.append(previous.get(box) or Row(box))
        for row in rows:
            if row in existing and _changed(self.working, prepared, row.box, regions):
                row.invalidate()
        self.rows = sorted(rows, key=_position)
        self.working = prepared
        self.exclusions = exclusions

    def nearest(self, current: Row | None) -> int:
        if not self.rows or not current:
            return 0
        if current in self.rows:
            return self.rows.index(current)
        center, _ = _position(current)
        return min(range(len(self.rows)), key=lambda i: abs(_position(self.rows[i])[0] - center))
