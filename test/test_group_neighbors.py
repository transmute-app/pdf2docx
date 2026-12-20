"""Coordinate filtering must preserve the exhaustive grouping and iteration order."""

from random import Random

import pymupdf as fitz
import pytest

from pdf2docx.common.Collection import Collection
from pdf2docx.common.Element import Element
from pdf2docx.common.share import TextDirection


class Label(Element):
    def __init__(self, box, direction=TextDirection.LEFT_RIGHT):
        super().__init__()
        self.bbox = fitz.Rect(box)
        self.direction = direction

    @property
    def text_direction(self):
        return self.direction


def groups(result):
    return [list(group) for group in result]


def labels(direction):
    rng = Random(225)
    items = []
    for index in range(75):
        x, y = rng.randrange(300), rng.randrange(500)
        box = x, y, x + rng.randrange(1, 42), y + rng.randrange(1, 31)
        mode = direction or list(TextDirection)[index % len(TextDirection)]
        items.append(Label(box, mode))
    # Nested intervals, with duplicates and a gap below the alignment tolerance.
    items.extend(Label((18, y, 88, y + 2), direction or TextDirection.LEFT_RIGHT)
                 for y in (12.0005, 10, 12.0005, 15, 16, 20, 22.002))
    return Collection(items)


@pytest.mark.parametrize("direction", [*TextDirection, None])
@pytest.mark.parametrize("factor", [0.0, 0.25, 0.9, -0.1])
@pytest.mark.parametrize("respect", [True, False])
def test_sweep_matches_exhaustive_rows_and_columns(direction, factor, respect):
    items = labels(direction)
    for method, predicate in [
        (items.group_by_rows, "horizontally_align_with"),
        (items.group_by_columns, "vertically_align_with"),
    ]:
        result = method(factor=factor, text_direction=respect, sorted=False)
        expected = items.group(lambda a, b: getattr(a, predicate)(b, factor, respect))
        assert groups(result) == groups(expected)


@pytest.mark.parametrize("direction", [*TextDirection, None])
def test_physical_rows_keep_direction_and_source_order(direction):
    items = labels(direction)
    assert groups(items.group_by_physical_rows()) == groups(items.group(lambda a, b: a.in_same_row(b)))


def test_overlapping_lines_retain_their_original_order():
    items = labels(None)

    def criterion(a, b):
        return a.get_main_bbox(b, threshold=0.5)

    assert groups(items._group_neighbors(criterion, 1)) == groups(items.group(criterion))


def test_disjoint_lines_do_not_compare_every_pair():
    items = Collection([Label((0, y, 80, y + 4)) for y in range(1000, 0, -10)])
    seen = []

    def pair(first, second):
        seen.append((first, second))
        return first.horizontally_align_with(second)

    assert len(items._group_neighbors(pair, 1)) == len(items)
    assert not seen
    items[2].bbox = fitz.Rect(0, 990, 80, 994)
    assert len(items._group_neighbors(pair, 1)) == len(items) - 1
    assert seen == [(items[1], items[2])]


def test_invalid_bounds_fall_back_to_exhaustive_search():
    items = labels(TextDirection.BOTTOM_TOP)
    items[10].bbox = fitz.Rect(0, 50, 20, 4)
    assert groups(items.group_by_rows(sorted=False)) == groups(
        items.group(lambda a, b: a.horizontally_align_with(b, text_direction=False))
    )
