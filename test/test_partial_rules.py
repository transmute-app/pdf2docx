"""Local rules in inferred tables must not divide labels in neighboring cells."""

from io import BytesIO

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.shape.Shape import Stroke
from pdf2docx.table.Border import Border, Borders
from pdf2docx.table.TablesConstructor import TablesConstructor


def report(rotation):
    with fitz.open() as pdf:
        page = pdf.new_page(width=520, height=300)
        page.insert_text((85, 165 if rotation == 90 else 55), "QUARTER / UNITS",
                         rotate=rotation, fontsize=12)
        for i in range(5):
            for x, title in [(125, "Group"), (240, "Amount"), (368, "Growth")]:
                page.insert_text((x, 60 + 30 * i), f"{title} {i}", fontsize=11)
        for y in (100, 160):
            page.draw_line((345, y), (439, y), color=(1, 0, 0), width=1.25)
        return pdf.tobytes()


@pytest.mark.parametrize("rotation, direction", [(90, "btLr"), (270, "tbRl")])
@pytest.mark.parametrize("mode", ["regular", "batched", "restored"])
def test_red_rules_only_in_last_column(rotation, direction, mode):
    output = BytesIO()
    with Converter(stream=report(rotation)) as converter:
        if mode == "batched":
            converter.convert_batched(output)
        elif mode == "restored":
            converter.parse()
            converter.restore(converter.store())
            converter.make_docx(output)
        else:
            converter.convert(output)
        rows, = converter.extract_tables(extract_stream_table=True)
        assert [row[0] for row in rows] == ["QUARTER / UNITS", None, None, None, None]
        assert [row[-1] for row in rows] == [f"Growth {i}" for i in range(5)]

    table, = Document(output).tables
    assert table._tbl.xpath(".//w:textDirection/@w:val") == [direction]
    assert table.cell(0, 0).text == "QUARTER / UNITS"
    assert len(table._tbl.xpath(".//w:tcBorders/*[@w:color='FF0000']")) == 4
    for row in table._tbl.tr_lst:
        for cell in row.tc_lst[:-1]:
            assert not cell.xpath(".//w:tcBorders/*[@w:color='FF0000']")


@pytest.mark.parametrize("vertical", [False, True])
@pytest.mark.parametrize("low, high, applies", [
    (-50, 3, False), (110, 175, False), (20, 80, False),
    (0, 70, False), (50, 110, False), (10.5, 89.5, True), (-5, 110, True),
])
def test_a_visible_rule_needs_to_reach_both_cell_edges(vertical, low, high, applies):
    edges = (Border(border_range=(0, 10)), Border(border_range=(90, 100)))
    border = Border("VI" if vertical else "HI", (40, 60), edges, reference=True)
    bbox = (50, low, 50, high) if vertical else (low, 50, high, 50)
    stroke = Stroke({"color": 0xFF00, "width": 1.5}).update_bbox(bbox)
    border.finalize_by_stroke(stroke)
    assert border.finalized is applies
    assert border.is_reference is not applies
    if applies:
        assert border.width == 1.5 and border.color == 0xFF00
    else:
        assert not any(edge.finalized for edge in edges)
        assert not stroke.is_determined


def test_only_create_references_for_missing_cell_edges():
    top, bottom, left, right = TablesConstructor._outer_borders((10, 10, 90, 90), (0, 0, 100, 100))
    middle = Border("VI", (45, 55), (top, bottom))
    rule = Border("HI", (35, 40), (left, middle))
    borders = Borders([top, bottom, left, right, middle, rule])
    borders._add_full_dummy_borders()
    matching = [b for b in borders if b.is_horizontal and (b.LRange, b.URange) == (35, 40)]
    assert matching[0] is rule
    extra, = matching[1:]
    assert extra.is_reference
    assert extra.get_boundary_borders() == (middle, right)
