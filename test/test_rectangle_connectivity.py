"""Rectangle intersections in rows of tables, lines and overlapping images."""

from itertools import permutations
from pathlib import Path
from random import Random

import pytest

from pdf2docx import Converter
from pdf2docx.common.algorithm import rectangle_connections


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
    with Converter(Path(__file__).parent / "samples" / "demo-table-empty-cell.pdf") as converter:
        converter.parse(pages=[3])
        row = converter.pages[3].sections[0][0].blocks[-1]
        assert row.num_rows == 1 and row.num_cols == 2
        left, right = row[0]
        assert left.blocks[0].num_cols == 3
        assert right.blocks[0].num_cols == 2
        assert "针对性强" in right.blocks[0].text[0][-1]
