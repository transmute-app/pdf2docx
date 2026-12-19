"""Recover the inner grid when a cell and its table share two borders."""

from io import BytesIO
import json
from zipfile import ZipFile

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter


def invoice(inset=6, height=13.5, text_size=11):
    # Based on the shared-border geometry reported in upstream issue 358.
    with fitz.open() as pdf:
        page = pdf.new_page(width=580, height=400)
        left, middle, right, end = 40, 208, 376, 544
        y = [50 + height * i for i in range(6)]
        page.draw_rect((left, y[0], end, y[-1]), width=0.5)
        for x, top, bottom in [(middle, 1, 2), (right, 0, 5),
                               (left + inset, 3, 5), (middle + inset, 3, 5)]:
            page.draw_line((x, y[top]), (x, y[bottom]), width=0.5)
        for row, start, stop in [(1, left, end), (2, left, right),
                                 (3, left + inset, right), (4, left + inset, right)]:
            page.draw_line((start, y[row]), (stop, y[row]), width=0.5)

        for row, values in enumerate([
            ["Summary", "", "Owner"],
            ["Cost", "Total", "West"],
            ["Quarterly totals", "", ""],
            ["Spring", "142", ""],
            ["Summer", "156", ""],
        ]):
            for x, text in zip([left, middle, right], values):
                if text:
                    padding = inset if row >= 3 else 0
                    page.insert_text((x + 5 + padding, y[row] + 10.5), text,
                                     fontsize=text_size, fontname="tiro")
        return pdf.tobytes()


@pytest.mark.parametrize("inset", [4.5, 6, 9])
def test_restore_grid_without_spacer_cells(inset):
    data = invoice(inset)
    with Converter(stream=data) as pdf:
        table, = pdf.extract_tables(include_metadata=True)
        assert table["rows"][0] == ["Summary", None, "Owner"]
        assert table["rows"][1] == ["Cost", "Total", "West"]
        assert table["rows"][2][1:] == [None, None]
        child, = table["nested_tables"]
        assert (child["row_index"], child["column_index"]) == (2, 0)
        assert child["table"]["rows"] == [["Spring", "142"], ["Summer", "156"]]
        output = BytesIO()
        pdf.make_docx(output)
        layout = json.loads(json.dumps(pdf.store()))

    with Converter(stream=data) as restored:
        other = BytesIO()
        restored.restore(layout)
        restored.make_docx(other)
    with ZipFile(output) as before, ZipFile(other) as after:
        assert before.read("word/document.xml") == after.read("word/document.xml")

    result, = Document(output).tables
    assert [col.width.pt for col in result.columns] == [168, 168, 168]
    assert result.cell(0, 0).width.pt == 336
    assert result.cell(1, 2)._tc is result.cell(2, 2)._tc
    host = result.cell(2, 0)
    assert host.width.pt == 336
    nested, = host.tables
    assert [c.width.pt for c in nested.columns] == pytest.approx([168, 168 - inset], abs=.2)
    assert nested.cell(1, 1).text == "156"

    # The label above the child must not push the last row out of view.
    label = host.paragraphs[0].paragraph_format
    assert label.line_spacing.pt + sum(row.height.pt for row in nested.rows) <= result.rows[2].height.pt
    assert nested.cell(1, 0).paragraphs[0].paragraph_format.line_spacing.pt <= 13.5


def test_regular_subdivided_rows_do_not_become_a_nested_table():
    with Converter(stream=invoice(inset=0)) as pdf:
        table, = pdf.extract_tables(include_metadata=True)
        assert table["nested_tables"] == []
        assert len(table["rows"]) == 5
        assert table["rows"][-1] == ["Summer", "156", None]
