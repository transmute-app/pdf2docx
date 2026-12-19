"""Overlapping merges cannot be represented by the rectangular Word table model."""

from io import BytesIO
import random

from docx import Document
import pymupdf
import pytest

from pdf2docx import Converter
from pdf2docx.table.TableStructure import CellStructure, TableStructure


def resolve(grid):
    structure = TableStructure.__new__(TableStructure)
    structure.cells = []
    for i, row in enumerate(grid):
        cells = []
        for j, size in enumerate(row):
            cell = CellStructure((j, i, j + 1, i + 1))
            cell.merged_cells = size
            cells.append(cell)
        structure.cells.append(cells)
    structure._resolve_merges(structure.x_cols, structure.y_rows)
    return structure.cells


def assert_partition(grid):
    chosen = set()
    for i, row in enumerate(grid):
        for j, cell in enumerate(row):
            if cell.is_merged:
                assert (i, j) in chosen
                continue
            height, width = cell.merged_cells
            assert tuple(cell.merged_bbox) == (j, i, j + width, i + height)
            coords = {(r, c) for r in range(i, i + height) for c in range(j, j + width)}
            assert not chosen.intersection(coords)
            chosen.update(coords)
    assert chosen == {(r, c) for r in range(len(grid)) for c in range(len(grid[0]))}


def test_crossed_interior_cells_from_upstream_176():
    grid = [[(1, 1)] * 13 for _ in range(5)]
    for i in range(4):
        for j in range(8 if i < 2 else 5, 13):
            grid[i][j] = (0, 0)
    grid[0][8] = (4, 5)
    grid[2][5] = (2, 8)
    cells = resolve(grid)
    assert cells[0][8].merged_cells == (4, 5)
    assert cells[2][5].merged_cells == (2, 3)
    assert_partition(cells)


def test_orphaned_continuations_are_editable():
    grid = [[(1, 1), (0, 1)], [(1, 0), (0, 0)]]
    cells = resolve(grid)
    assert all(c.merged_cells == (1, 1) for row in cells for c in row)
    assert_partition(cells)


def test_inconsistent_borders_always_give_a_rectangular_partition():
    rng = random.Random(176)
    for _ in range(100):
        rows, cols = rng.randrange(1, 10), rng.randrange(1, 10)
        grid = [
            [
                (0, 0)
                if rng.random() < 0.6
                else (rng.randint(1, rows), rng.randint(1, cols))
                for _ in range(cols)
            ]
            for _ in range(rows)
        ]
        cells = resolve(grid)
        assert_partition(cells)
        assert all(
            not cells[i][j].is_merged
            for i in range(rows)
            for j in range(cols)
            if 0 not in grid[i][j]
        )


@pytest.mark.parametrize("batched", [False, True])
def test_missing_corner_keeps_every_label(batched, tmp_path):
    # Two partial borders suggest intersecting merges in the top right and
    # bottom left. The bottom row supplies all original column boundaries.
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        for y, end in [(40, 340), (80, 140), (120, 340), (160, 340)]:
            page.draw_line((40, y), (end, y))
        for x, top, bottom in [
            (40, 40, 160),
            (140, 40, 80),
            (140, 120, 160),
            (240, 120, 160),
            (340, 40, 160),
        ]:
            page.draw_line((x, top), (x, bottom))
        for x, y, label in [
            (50, 65, "First"),
            (150, 65, "Tall"),
            (50, 105, "Next"),
            (50, 145, "One"),
            (150, 145, "Two"),
            (250, 145, "Three"),
        ]:
            page.insert_text((x, y), label)
        data = pdf.tobytes()
    output = tmp_path / "corners.docx" if batched else BytesIO()
    with Converter(stream=data) as converter:
        (converter.convert_batched if batched else converter.convert)(
            output, raw_exceptions=True
        )
    (table,) = Document(output).tables
    assert len(table.rows) == len(table.columns) == 3
    labels = table._tbl.xpath(".//w:t/text()")
    assert sorted(labels) == sorted(["First", "Tall", "Next", "One", "Two", "Three"])
