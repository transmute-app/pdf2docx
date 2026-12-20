"""Iterables used for filtering page content and assigning tables."""

import pytest

from pdf2docx.common.Collection import BaseCollection
from pdf2docx.layout.Blocks import Blocks
from pdf2docx.shape.Shape import Fill
from pdf2docx.shape.Shapes import Shapes
from pdf2docx.table.Cells import Cells
from pdf2docx.table.Row import Row
from pdf2docx.table.TableBlock import TableBlock
from pdf2docx.text.Line import Line


class BoundedCollection(BaseCollection):
    def append(self, value):
        # Fail promptly if a regression starts consuming the newly added items.
        assert len(self) < 6
        super().append(value)


@pytest.mark.parametrize("source", [
    lambda c: c, lambda c: c._instances, iter, lambda c: (item for item in c),
])
def test_extend_from_self_only_reads_original_contents(source):
    values = BoundedCollection((1, 2, 3))
    values.extend(source(values))
    assert list(values) == [1, 2, 3, 1, 2, 3]


def test_reset_from_self_and_delayed_filter():
    values = BaseCollection((1, 0, 2, 3))
    assert values.reset(values) is values
    assert list(values) == [1, 2, 3]

    def odd():
        yield from (item for item in values if item % 2)

    values.reset(odd())
    assert list(values) == [1, 3]
    values.reset()
    values.extend(None)
    assert not values


def test_failed_iterator_leaves_original_items_intact():
    def broken():
        yield 42
        raise ValueError("incomplete")

    values = BaseCollection([5, 6])
    for method in (values.reset, values.extend):
        with pytest.raises(ValueError, match="incomplete"):
            method(broken())
        assert list(values) == [5, 6]


def test_self_assignment_keeps_merged_cells_and_parent():
    row = Row()
    cells = Cells(parent=row).restore([{"bbox": (1, 2, 30, 40)}, None])
    first, merged = cells
    cells.reset(iter(cells))
    assert list(cells) == [first, merged]
    assert not merged
    assert first.parent is merged.parent is row
    assert row.bbox == first.bbox


@pytest.mark.parametrize("source", [iter, tuple, list, Blocks])
def test_each_table_receives_its_blocks_and_shapes_from_one_pass_input(source):
    tables = [TableBlock({"rows": [{"cells": [{"bbox": (x, 0, x + 100, 90)}]}]})
              for x in (0, 100)]
    lines = [Line().update_bbox((x, 10, x + 30, 40)) for x in (15, 115, 215)]
    fills = [Fill({"bbox": line.bbox, "color": 123}) for line in lines]
    blocks = Blocks(lines)
    shapes = Shapes(fills)
    blocks.assign_to_tables(source(tables))
    shapes.assign_to_tables(source(tables))
    assert list(blocks) == [lines[-1], *tables]
    assert list(shapes) == [fills[-1]]
    for index, table in enumerate(tables):
        cell = table[0][0]
        assert list(cell.blocks) == [lines[index]]
        assert list(cell.shapes) == [fills[index]]
        assert lines[index].parent is fills[index].parent is cell


@pytest.mark.parametrize("values", [None, [], ()])
def test_no_tables_leaves_contents_alone(values):
    line = Line().update_bbox((10, 5, 20, 15))
    shape = Fill({"bbox": line.bbox})
    blocks = Blocks([line])
    shapes = Shapes([shape])
    blocks.assign_to_tables(values)
    shapes.assign_to_tables(values)
    assert list(blocks) == [line]
    assert list(shapes) == [shape]
