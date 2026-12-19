"""Check the table geometry seen by fixed-layout Word readers."""

from io import BytesIO
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
import pymupdf
import pytest

from pdf2docx import Converter
from pdf2docx.table.TableBlock import TableBlock


def assert_grid(document):
    tables = list(document.element.body.iter(qn("w:tbl")))
    assert tables
    for table in tables:
        assert table.tblPr.xpath("w:tblCellMar/w:start/@w:w") == ["0"]
        assert table.tblPr.xpath("w:tblCellMar/w:end/@w:w") == ["0"]
        grid = [col.w.twips for col in table.tblGrid.gridCol_lst]
        assert all(width > 0 for width in grid)
        for row in table.tr_lst:
            start = 0
            for cell in row.tc_lst:
                end = start + cell.grid_span
                # Each column is separately rounded to the nearest twentieth of a point.
                assert abs(cell.width.twips - sum(grid[start:end])) <= cell.grid_span
                start = end
            assert start == len(grid)


@pytest.mark.parametrize(
    "name",
    [
        "demo-table",
        "demo-table-empty-cell",
        "demo-table-shading-highlight",
        "demo-table-nested",
        "demo-table-shading",
    ],
)
def test_table_grid_matches_cell_widths(name):
    output = BytesIO()
    with Converter(Path(__file__).parent / "samples" / f"{name}.pdf") as converter:
        converter.convert(output, raw_exceptions=True)
    assert_grid(Document(output))


@pytest.mark.parametrize("mode", ["direct", "batched", "workers", "restored"])
def test_uneven_columns_across_merges(mode, tmp_path):
    source = tmp_path / "table.pdf"
    output = tmp_path / "result.docx"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        for x, top in [(40, 40), (100, 120), (240, 40), (330, 40)]:
            page.draw_line((x, top), (x, 160))
        for y, left in [(40, 40), (80, 240), (120, 40), (160, 40)]:
            page.draw_line((left, y), (330, y))
        for x, y, label in [
            (50, 70, "Merged"),
            (250, 65, "B"),
            (250, 105, "C"),
            (50, 145, "D"),
            (120, 145, "E"),
            (250, 145, "F"),
        ]:
            page.insert_text((x, y), label)
        pdf.save(source)

    with Converter(source) as converter:
        if mode == "batched":
            converter.convert_batched(output, batch_size=1)
        elif mode == "restored":
            converter.parse(**converter.default_settings)
            with Converter(source) as restored:
                restored.restore(converter.store())
                restored.make_docx(output, **restored.default_settings)
        else:
            converter.convert(
                output,
                multi_processing=mode == "workers",
                cpu_count=1,
                raw_exceptions=True,
            )
    doc = Document(output)
    assert_grid(doc)
    table = doc.tables[0]
    assert [c.width.pt for c in table.columns] == pytest.approx([60, 140, 90])
    continuation = table._tbl.tr_lst[1].tc_lst[0]
    assert continuation.vMerge == "continue" and continuation.grid_span == 2
    assert continuation.width.pt == pytest.approx(200)


def test_unknown_column_border_keeps_default_grid():
    raw = {
        "height": 30,
        "cells": [{"bbox": (0, 10, 125, 40), "merged_cells": (1, 2)}, None],
    }
    block = TableBlock({"rows": [raw]})
    table = Document().add_table(1, 2)
    before = [c.width for c in table.columns]
    block.make_docx(table)
    assert [c.width for c in table.columns] == before
    assert block._column_widths() is None


def test_degenerate_geometry_is_not_written():
    raw = {"cells": [{"bbox": (30, 20, 30, 50)}]}
    assert TableBlock({"rows": [raw]})._column_widths() is None
