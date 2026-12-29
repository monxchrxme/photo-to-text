from collections import Counter

import numpy as np
import pytest
from PIL import Image, ImageChops, ImageDraw, ImageFont

from photo_to_text.annotations import annotate, marked_pages
from photo_to_text.data import degrade, fonts, sheets
from photo_to_text.document import Page
from photo_to_text.layout import detect
from photo_to_text.marks import Exclusions, Mark, find_marks


def test_print_special_characters_and_mixed_alphabets_are_not_marks():
    for sheet in sheets(24, 42):
        assert not find_marks(sheet.image)
    assert not find_marks(Image.new("RGB", (900, 400), "white"))


def test_underscores_in_a_token_do_not_count_as_underlining():
    page = Image.new("L", (800, 390), 250)
    draw = ImageDraw.Draw(page)
    for i in range(6):
        draw.text(
            (40, i * 64 + 22),
            "1. a________________q / 0O. @!д",
            font=ImageFont.truetype(fonts()[i % 3], 31),
            fill=15,
        )
    assert not find_marks(page)
    assert not find_marks(degrade(page, np.random.default_rng(42)))


def test_restoring_a_mark_outside_a_confirmed_crop_keeps_confirmation():
    page = Page(annotate(next(sheets(6, 42)), 42))
    page.apply(page.exclusions.all(True))
    first = page.rows[0]
    first.receive("v5", "подтверждено")
    first.checked = True
    assert first.box[2] < page.exclusions.items[0].box[0]
    page.apply(page.exclusions.all(False))
    assert len(page.rows) == 6 and page.rows[0] is first
    assert first.checked and first.answers == {"v5": "подтверждено"}


@pytest.mark.parametrize("scale", [1, 3])
def test_ring_around_text_is_a_stencil_at_original_resolution(scale):
    image = Image.new("RGB", (740, 250), "white")
    pen = ImageDraw.Draw(image)
    pen.ellipse((35, 35, 399, 188), outline="#0b45b2", width=8)
    pen.text((80, 87), "A_0O.@#/l-1", fill="black", font_size=40)
    photo = image.resize((image.width * scale, image.height * scale))
    before = photo.copy()
    state = Exclusions(find_marks(photo))
    assert len(state.items) == 1
    assert state.render(photo) is photo
    out = state.all(True).render(photo)
    field = tuple(v * scale for v in pen.textbbox((80, 87), "A_0O.@#/l-1", font_size=40))
    assert ImageChops.difference(out.crop(field), photo.crop(field)).getbbox() is None
    assert out.getpixel((217 * scale, 39 * scale)) == (255, 255, 255)
    assert ImageChops.difference(before, photo).getbbox() is None


def test_selective_filtering_and_full_undo():
    photo = Image.new("L", (800, 500), 255)
    draw = ImageDraw.Draw(photo)
    draw.line([(32, 120), (96, 161), (206, 42)], fill=30, width=8)
    draw.line([(360, 270), (625, 273)], fill=30, width=7)
    state = Exclusions(find_marks(photo))
    a, b = state.items
    selected = state.toggle(a)
    out = selected.render(photo)
    assert out.getpixel((32, 120)) == 255 and out.getpixel((520, 272)) == 30
    assert selected.toggle(a) == state
    assert selected.all(False).render(photo) is photo
    assert selected.all(True).selected == {a, b}
    assert selected.all(True).render(photo).getextrema() == (255, 255)


@pytest.mark.parametrize("diameter", [1, 2, 7, 18])
def test_brush_diameter_edge_clipping_and_manual_area(diameter):
    point = Mark.brush([(25, 25)], diameter, (50, 50))
    assert point.mask.getbbox() == (0, 0, diameter, diameter)
    brush = Mark.brush([(-2, -4), (50, 50), (140, 101)], diameter, (100, 100))
    assert brush.box == (0, 0, 100, 100)
    assert brush.mask.getpixel((50, 50)) == 255 and brush.mask.getpixel((15, 74)) == 0
    source = Image.new("RGB", (100, 100), "white")
    draw = ImageDraw.Draw(source)
    draw.rectangle((50, 50, 59, 59), fill="#000000")
    area = Mark((50, 50, 60, 60), "area")
    masks = Exclusions().add(area).add(brush)
    assert masks.selected == {area, brush}
    assert masks.remove(brush).render(source).getextrema() == ((255, 255),) * 3
    assert masks.remove(area).render(source).getpixel((50, 50)) == (255, 255, 255)
    assert source.getpixel((50, 50)) == (0, 0, 0)


def test_removing_bridge_resegments_and_restores_without_losing_other_work():
    photo = annotate(next(sheets(6, 42)), 42, join_rows=True)
    page = Page(photo)
    assert len(page.rows) == 5
    edit = page.rows[2]
    edit.edit("Сохранить 0O!")
    edit.receive("v5", "из модели")
    edit.checked = True
    bridge = next(m for m in page.exclusions.items if m.box[3] - m.box[1] > 75)
    page.apply(page.exclusions.toggle(bridge))
    assert len(page.rows) == 6
    assert page.nearest(edit) == 3
    assert page.rows[3] is edit and edit.checked and edit.answers["v5"] == "из модели"
    page.apply(page.exclusions.all(False))
    assert page.working is photo
    assert len(page.rows) == 5 and edit.checked and edit.text == "Сохранить 0O!"


def test_changes_only_invalidate_affected_rows_and_retain_custom_geometry():
    page = Page(next(sheets(6, 42)).image.convert("RGB"))
    first, second, third, fourth, removed, last = page.rows
    for i, row in enumerate(page.rows):
        row.receive("v5", str(i))
    first.checked = True
    first.receive("v6", None)
    second.edit("Точно  АA")
    second.checked = True
    page.remove(removed)
    page.set_box((22, last.box[1], 320, last.box[3]), last)
    extra = page.set_box((510, last.box[1], 600, last.box[3]))
    state = page.exclusions.add(Mark((18, 30, 51, 60), "area"))
    page.apply(state)
    assert first.manual and not first.checked and first.text == "0"
    assert not first.answers and not first.errors
    assert second.checked and second.text == "Точно  АA" and second.answers == {"v5": "1"}
    assert page.rows == [first, second, third, fourth, last, extra]
    page.apply(state.all(False))
    assert page.rows == [first, second, third, fourth, last, extra]
    assert first.text == "0" and not first.checked


def test_paired_suite_uses_gui_segmentation_and_identical_reference():
    samples = list(marked_pages(12, 42))
    assert len(samples) == 12 and len(Counter(s.expected for s in samples)) == 2
    assert all(n == 2 for n in Counter(s.group for s in samples).values())
    for i in range(0, len(samples), 3):
        base, marked, filtered = samples[i : i + 3]
        assert base.expected == marked.expected == filtered.expected
        assert len(base.images) == len(filtered.images) == 6
    assert len(samples[7].images) == 5
    original = annotate(next(sheets(6, 42)), 42)
    assert len(detect(original)) == 6
