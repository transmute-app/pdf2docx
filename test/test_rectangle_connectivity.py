"""Rectangle intersections in rows of tables, lines and overlapping images."""

from itertools import permutations
from pathlib import Path
from random import Random

import numpy as np
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.common.algorithm import get_area, rectangle_connections, xy_project_profile


def test_only_positive_area_counts():
    boxes = [(0, 0, 5, 5), (5, 0, 10, 5), (0, 5, 5, 10)]
    assert rectangle_connections(boxes, 0, 0) == [set(), set(), set()]
    assert rectangle_connections(boxes, 0.1, 0) == [{1}, {0}, set()]
    assert rectangle_connections(boxes, 0, 0.1) == [{2}, set(), {0}]
    assert not rectangle_connections([], 2, 2)


def test_collapsed_image_cannot_bridge_groups():
    boxes = [(0, 0, 10, 10), (4, 0, 5, 10), (2, 4, 8, 6)]
    assert rectangle_connections(boxes, -1, -1) == [set(), set(), set()]


def test_tied_edges_in_any_order():
    boxes = [(0, 0, 5, 5), (0, 1, 5, 2), (0, 3, 5, 4), (0, 3, 5, 5)]
    for order in permutations(range(len(boxes))):
        graph = rectangle_connections([boxes[i] for i in order], 0, 0)
        pairs = {(min(order[i], order[j]), max(order[i], order[j]))
                 for i, adjacent in enumerate(graph) for j in adjacent}
        assert pairs == {(0, 1), (0, 2), (0, 3), (2, 3)}


@pytest.mark.parametrize("dx, dy", [(0, 0), (0.5, 0.5), (-1, -0.5), (1, -1)])
def test_every_pair_agrees_with_brute_force(dx, dy):
    rng = Random(4432)
    for n in range(1, 45):
        boxes = []
        for _ in range(n):
            x, y = rng.randrange(16), rng.randrange(16)
            boxes.append([x, y, x + rng.randint(1, 9), y + rng.randint(1, 9)])
        original = [box[:] for box in boxes]
        graph = rectangle_connections(iter(boxes), dx, dy)
        assert boxes == original
        for i, a in enumerate(boxes):
            assert graph[i] == {
                j for j, b in enumerate(boxes)
                if i != j
                and max(a[0], b[0]) - dx < min(a[2], b[2]) + dx
                and max(a[1], b[1]) - dy < min(a[3], b[3]) + dy
            }


def test_adjacent_tables_stay_in_the_same_row():
    with fitz.open() as pdf:
        page = pdf.new_page(width=540, height=460)
        for grid in [(50, 90, 140, 215), (226, 320, 480)]:
            for x in grid:
                page.draw_line((x, 100), (x, 270))
            for y in (100, 270):
                page.draw_line((grid[0], y), (grid[-1], y))
        for x, text in [(60, "A"), (105, "B"), (159, "C"), (244, "D"), (330, "E")]:
            page.insert_text((x, 180), text)
        data = pdf.tobytes()

    with Converter(stream=data) as converter:
        left, right = converter.extract_tables(include_metadata=True)
        assert left["rows"] == [["A", "B", "C"]]
        assert right["rows"] == [["D", "E"]]
        assert left["bbox"][2] < right["bbox"][0]
        assert left["bbox"][1::2] == right["bbox"][1::2] == [100, 270]


def test_filled_intersections_keep_the_entire_row_in_one_grid():
    # Reconnecting the short filled corners recovers two complete grids
    # instead of a stream table containing fragments of the last row.
    with Converter(Path(__file__).parent / "samples" / "demo-table-empty-cell.pdf") as converter:
        fourth, fifth = converter.extract_tables(pages=[3, 4], include_metadata=True)
        for table, count in [(fourth, 8), (fifth, 7)]:
            assert table["kind"] == "lattice"
            assert len(table["rows"]) == count
            assert all(len(row) == 5 for row in table["rows"])
            assert table["rows"][-1][0] is None
            assert table["rows"][-1][1].strip() == "2"
            assert "评分因素" in table["rows"][-3][2]
        assert "施工组织计划" in fourth["rows"][-1][2]
        assert "针对性强" in fourth["rows"][-1][-1]
        assert "同类业绩" in fifth["rows"][-1][2]
        assert "评分标准" in fifth["rows"][-1][-1]


@pytest.mark.parametrize("other", [
    (-4, -3, 0, 1), (1, -4, 3, -2), (1, 2, 7, 8), (2, 2, 3, 3),
    (-3, -3, 12, 12), (1.5, 2, 5.25, 6), (3, 1, 3, 2),
])
def test_shared_area_matches_page_geometry(other):
    box = (0, 0, 5, 5)
    overlap = (fitz.Rect(box) & fitz.Rect(other)).get_area()
    assert get_area(box, other) == get_area(other, box) == overlap


def test_projection_keeps_source_and_marks_only_occupied_rows_and_columns():
    binary = np.array([[255, 0, 255], [0, 0, 0]], dtype=np.uint8)
    image = np.repeat((255 - binary)[:, :, None], 3, axis=2)
    profile = xy_project_profile(image, binary, gap=1, dw=3, dh=2)
    assert profile.shape == (5, 7, 3)
    np.testing.assert_array_equal(profile[3:, :3], image)
    np.testing.assert_array_equal(profile[:2, :3, 0], [[255, 255, 255], [0, 255, 0]])
    np.testing.assert_array_equal(profile[3:, 4:, 0], [[0, 0, 255], [255, 255, 255]])
    assert np.all(profile[2, :] == 255) and np.all(profile[:, 3] == 255)
