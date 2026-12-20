"""Reject incomplete grids before accessing row or column coordinates."""

from io import BytesIO

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.shape.Shape import Fill, Stroke
from pdf2docx.table.TableStructure import CellStructure, TableStructure


SETTINGS = {"min_border_clearance": 2, "max_border_width": 6}


def stroke(segment, width=0.5):
    return Stroke({"start": segment[:2], "end": segment[2:], "width": width})


def bracket(width=4, vertical=False):
    segments = [(40, 40, 40 + width, 40), (40, 80, 40 + width, 80), (40, 40, 40, 80)]
    if vertical:
        return [(y0, x0, y1, x1) for x0, y0, x1, y1 in segments]
    return segments


@pytest.mark.parametrize("width", [3, 4, 5, 6])
@pytest.mark.parametrize("vertical", [False, True])
def test_short_bracket_has_neither_cells_nor_a_table_region(width, vertical):
    rules = [stroke(seg) for seg in bracket(width, vertical)]
    structure = TableStructure(rules, **SETTINGS).parse([])
    assert structure.num_rows == structure.num_cols == 0
    assert structure.bbox.is_empty
    assert structure.x_cols == structure.y_rows == []
    assert not structure.to_table_block()
    assert not any(rule.is_determined for rule in rules)


@pytest.mark.parametrize("batched", [False, True])
@pytest.mark.parametrize("shaded", [False, True])
def test_bracket_does_not_discard_surrounding_text(batched, shaded):
    with fitz.open() as pdf:
        page = pdf.new_page(width=350, height=220)
        if shaded:
            page.draw_rect((110, 100, 210, 140), color=None, fill=(0.5, 0.8, 0.8))
        for segment in bracket():
            page.draw_line(segment[:2], segment[2:], width=0.5)
        page.insert_text((66, 60), "Unrelated text")
        source = pdf.tobytes()
    output = BytesIO()
    with Converter(stream=source) as converter:
        convert = converter.convert_batched if batched else converter.convert
        convert(output, raw_exceptions=True)
    document = Document(output)
    assert [p.text for p in document.paragraphs if p.text.strip()] == ["Unrelated text"]
    assert not document.tables


def test_wide_enough_bracket_still_gets_an_inferred_edge():
    rules = [stroke(seg) for seg in bracket(10)]
    table = TableStructure(iter(rules), **SETTINGS).parse([]).to_table_block()
    assert table.num_rows == table.num_cols == 1
    assert table[0][0].border_width == (0.5, 0, 0.5, 0.5)


def test_both_cells_can_share_a_single_shading_candidate():
    fill = Fill({"bbox": (10, 10, 90, 60), "color": 0xA3CCFF})
    segments = [(10, 10, 90, 10), (10, 60, 90, 60)]
    segments.extend((x, 10, x, 60) for x in (10, 50, 90))
    structure = TableStructure([fill, *map(stroke, segments)], **SETTINGS)
    table = structure.parse(iter([fill])).to_table_block()
    assert [cell.bg_color for cell in table[0]] == [fill.color, fill.color]


def test_collapsed_cell_has_no_border_to_measure():
    cell = CellStructure((30, 10, 30, 20))
    rule = stroke((10, 10, 50, 10))
    assert cell._get_border_stroke([rule]).width == 0
    with pytest.raises(ValueError, match="Parse cell borders"):
        cell.parse_shading([])
