import random
from collections import Counter

import pytest
from PIL import Image, ImageDraw

from photo_to_text.data import ORDERS, Sample, flatten, record, segment, synthetic


def test_all_orders_and_partial_labels():
    rng = random.Random(42)
    rows = [record(i, rng)[1] for i in range(60)]
    orders = Counter(tuple(key for key, _, _ in row) for row in rows)
    assert orders == dict.fromkeys(ORDERS, 10)
    prefixes = {label for row in rows for _, label, _ in row}
    assert {"", "пароль: ", "pass: "} <= prefixes
    assert any("я" in v for row in rows for _, _, v in row)


def test_paired_conditions_and_last_incomplete_page():
    samples = list(synthetic(8, 42))
    for role, count in (("site", 8), ("login", 8), ("password", 8), ("page", 2)):
        clean = [s for s in samples if s.group == "clean/" + role]
        photo = [s for s in samples if s.group == "photo/" + role]
        assert len(clean) == len(photo) == count
        assert [s.expected for s in clean] == [s.expected for s in photo]
        assert clean[0].images[0].tobytes() != photo[0].images[0].tobytes()
    for mode in ("clean", "photo"):
        pages = [s for s in samples if s.group == mode + "/page"]
        assert [len(s.images) for s in pages] == [6, 2]
        lines = [row for page in pages for row in page.expected.splitlines()]
        assert [row.split(". ")[0] for row in lines] == list(map(str, range(1, 9)))


def test_synthetic_repeatable_and_seeded():
    def signature(seed):
        return [(s.expected, s.images[0].tobytes()) for s in synthetic(2, seed)]

    assert signature(17) == signature(17)
    assert signature(17) != signature(18)


def test_mixed_uses_references_and_keeps_printed_fields():
    notes = []
    for label in ("дом", "кот"):
        im = Image.new("RGB", (78, 40), "white")
        ImageDraw.Draw(im).rectangle((5, 5, 60, 33), fill="black")
        notes.append(Sample("test", label, (im,)))
    mixed = list(synthetic(3, 42, fields=False, notes=iter(notes)))
    assert [s.expected for s in mixed if s.group == "clean/note"] == ["дом", "кот"]
    for s in mixed:
        if s.group.endswith("page"):
            assert len(s.images) == 3
            assert s.expected.count("дом") == s.expected.count("кот") == 1


@pytest.mark.parametrize("color", [0, 130, 255])
def test_blank_is_not_a_row(color):
    image = Image.new("L", (700, 500), color)
    assert segment(image) == ()
    assert flatten(image).size == image.size
