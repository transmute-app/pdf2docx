"""Write Word table properties in schema order with the proper units."""

from io import BytesIO

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.oxml.ns import qn
import pytest

from pdf2docx.common import docx
from pdf2docx.table.TableBlock import TableBlock


def tags(parent):
    return [node.tag.rsplit("}", 1)[-1] for node in parent]


def test_repeated_updates_leave_one_set_of_properties_in_order():
    doc = Document()
    table = doc.add_table(1, 1)
    table.autofit = False
    cell = table.cell(0, 0)
    cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
    for i in (1, 2):
        docx.indent_table(table, i * 1.23)
        docx.set_vertical_cell_direction(cell)
        docx.set_cell_margins(cell, end=5)
        docx.set_cell_margins(cell, start=10 * i)
        docx.set_cell_shading(cell, 0x000FFA)
        docx.set_cell_border(cell, end={"val": "single", "color": "#FF0033"})
        docx.set_cell_border(cell, top={"val": "single", "sz": 3.76 * i})
    output = BytesIO()
    doc.save(output)
    table = Document(output).tables[0]
    props = table._tbl.tblPr
    assert tags(props) == ["tblW", "tblInd", "tblLayout", "tblCellMar", "tblLook"]
    assert props.xpath("./w:tblInd/@w:w") == ["49"]
    assert tags(props.find(qn("w:tblCellMar"))) == ["start", "end"]
    assert props.xpath("./w:tblCellMar/*/@w:w") == ["0", "0"]
    assert props.xpath("./w:tblCellMar/*/@w:type") == ["dxa", "dxa"]
    cell_props = table.cell(0, 0)._tc.tcPr
    assert tags(cell_props) == ["tcW", "tcBorders", "shd", "tcMar", "textDirection", "vAlign"]
    assert tags(cell_props.find(qn("w:tcMar"))) == ["start", "end"]
    assert cell_props.xpath("./w:tcMar/w:start/@w:w") == ["20"]
    assert tags(cell_props.find(qn("w:tcBorders"))) == ["top", "end"]
    assert cell_props.xpath("./w:tcBorders/w:top/@w:sz") == ["8"]
    assert cell_props.xpath("./w:tcBorders/w:end/@w:color") == ["FF0033"]
    assert cell_props.xpath("./w:shd/@w:fill") == ["000FFA"]
    assert cell_props.xpath("./w:shd/@w:val") == ["clear"]


@pytest.mark.parametrize("width, size", [(0, None), (0.1, "2"), (1.2, "10"), (14.5, "96")])
def test_pdf_rule_width_and_colors(width, size):
    raw = {
        "bbox": (20, 20, 90, 40),
        "border_width": (width,) * 4,
        "border_color": (0x000000, 0x0000FF, 0x00FF00, 0xFF0000),
    }
    block = TableBlock({"rows": [{"height": 20, "cells": [raw]}]})
    table = Document().add_table(1, 1)
    block.make_docx(table)
    props = table.cell(0, 0)._tc.tcPr
    if size is None:
        assert not props.xpath("./w:tcBorders")
    else:
        assert props.xpath("./w:tcBorders/*/@w:sz") == [size] * 4
        assert tags(props.find(qn("w:tcBorders"))) == ["top", "start", "bottom", "end"]
        assert props.xpath("./w:tcBorders/*/@w:color") == ["000000", "FF0000", "00FF00", "0000FF"]
