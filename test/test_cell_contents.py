"""Find nearby table content without changing clipping or source order."""

from random import Random
from types import SimpleNamespace

import pymupdf as fitz
import pytest

from pdf2docx.table.Cell import Cell
from pdf2docx.table.TableBlock import TableBlock, _CellContents


def item(*coords):
    return SimpleNamespace(bbox=fitz.Rect(*coords))


def test_adjacent_edges_and_overlapping_rows():
    spanning = item(5, 0, 10, 200)
    low = item(2, 90, 7, 95)
    high = item(2, 72, 8, 81)
    entries = [
        low, item(1, 100, 4, 110), item(0, 70, 2, 71), spanning, high,
        item(10, 72, 20, 79), item(-1, 80, 0, 85), low,
    ]
    contents = _CellContents(iter(entries))
    assert contents.overlapping(fitz.Rect(0, 71, 10, 100)) == [low, spanning, high, low]
    assert contents.overlapping(fitz.Rect(0, 181, 10, 190)) == [spanning]
    assert contents.overlapping(fitz.Rect(30, 0, 60, 10)) == []
    assert _CellContents([]).overlapping(fitz.Rect(0, 0, 5, 6)) == []


def test_index_matches_exhaustive_search_on_unsorted_boxes():
    rng = Random(163)

    def box():
        x, y = rng.randint(-8, 58), rng.randint(-4, 300)
        return fitz.Rect(x, y, x + rng.randint(1, 50), y + rng.randint(1, 60))

    items = [SimpleNamespace(bbox=box()) for _ in range(350)]
    contents = _CellContents(items)
    for _ in range(125):
        area = box()
        assert contents.overlapping(area) == [i for i in items if area.intersects(i.bbox)]


@pytest.mark.parametrize("action", ["assign_blocks", "assign_shapes"])
def test_index_keeps_crossing_content_and_skips_empty_merged_cells(action, monkeypatch):
    raw = {"rows": [
        {"cells": [{"bbox": (0, 0, 50, 60), "merged_cells": (2, 1)}, {"bbox": (50, 0, 100, 30)}]},
        {"cells": [None, {"bbox": (50, 30, 100, 60), "border_width": [4] * 4}]},
    ]}
    table = TableBlock(raw)
    tall = item(40, 20, 60, 50)
    lower = item(10, 35, 20, 45)
    border = item(50, 33, 51, 45)
    seen = []
    monkeypatch.setattr(Cell, action, lambda cell, group: seen.append(group))
    getattr(table, action)([lower, tall, border])
    last = [tall] if action == "assign_shapes" else [tall, border]
    assert seen == [[lower, tall], [tall], last]


def test_large_grid_only_visits_blocks_in_their_own_cell(monkeypatch):
    def cell(x, y):
        return {"bbox": (x, y, x + 10, y + 10)}

    table = TableBlock({"rows": [
        {"cells": [cell(x, y) for x in range(0, 100, 10)]} for y in range(0, 600, 10)
    ]})
    items = [item(x + 1, y + 1, x + 4, y + 8)
             for x in range(0, 100, 10) for y in range(0, 600, 10)]
    calls = []
    monkeypatch.setattr(Cell, "_assign_block", lambda cell, block: calls.append(block))
    table.assign_blocks(items)
    assert len(calls) == len(items) == 600
    assert {id(entry) for entry in calls} == {id(entry) for entry in items}
