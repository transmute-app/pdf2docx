"""Table rendering should build the logical python-docx grid once per table."""

from io import BytesIO

from docx import Document
from docx.table import Table
import pytest

from pdf2docx.table.TableBlock import TableBlock


def cell(i, j, height=1, width=1):
    return {
        "bbox": (
            20 + j * 30,
            20 + i * 15,
            20 + (j + width) * 30,
            20 + (i + height) * 15,
        ),
        "merged_cells": (height, width),
        "border_width": (1, 1, 1, 1),
        "border_color": (0, 0, 0, 0),
    }


@pytest.mark.parametrize("rows, cols", [(2, 3), (20, 12), (60, 20)])
def test_grid_traversals_do_not_scale_with_cell_count(monkeypatch, rows, cols):
    block = TableBlock(
        {
            "rows": [
                {"height": 15, "cells": [cell(i, j) for j in range(cols)]}
                for i in range(rows)
            ]
        }
    )
    table = Document().add_table(rows, cols)
    lookups = []
    original = Table._cells.fget

    def counted(table):
        lookups.append(table)
        return original(table)

    monkeypatch.setattr(Table, "_cells", property(counted))
    block.make_docx(table)
    assert len(lookups) <= 1
    assert len(table._tbl.xpath(".//w:tcBorders")) == rows * cols
    assert all(column.width.pt == 30 for column in table.columns)


def test_distinct_merges_keep_their_own_geometry():
    block = TableBlock(
        {
            "rows": [
                {
                    "height": 15,
                    "cells": [cell(0, 0, 2, 2), None, cell(0, 2), cell(0, 3)],
                },
                {"height": 15, "cells": [None, None, cell(1, 2, 2, 2), None]},
                {"height": 15, "cells": [cell(2, 0), cell(2, 1), None, None]},
            ]
        }
    )
    document = Document()
    block.make_docx(document.add_table(3, 4))
    output = BytesIO()
    document.save(output)
    table = Document(output).tables[0]
    assert table.cell(1, 1)._tc is table.cell(0, 0)._tc
    assert table.cell(2, 3)._tc is table.cell(1, 2)._tc
    assert table.cell(1, 1)._tc is not table.cell(1, 2)._tc
    assert table.cell(2, 3).width.pt == table.cell(0, 0).width.pt == 60
    assert table.cell(2, 1).width.pt == 30
