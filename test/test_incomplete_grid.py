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


@pytest.mark.parametrize("direction", ["row", "col"])
@pytest.mark.parametrize("segments, expected", [
    ([(0, 50), (0, 50)], 0),
    ([(0, 45), (15, 70)], 0),
    ([(0, 74), (10, 30)], 0),
    ([(0, 45), (45, 75)], 1),
    ([(0, 60), (40, 75)], 1),
    ([(-30, 35), (60, 130)], 1),
])
def test_painted_length_counts_each_interval_once(direction, segments, expected):
    cell = CellStructure((0, 0, 100, 100))
    rules = [stroke((a, 0, b, 0) if direction == "row" else (0, a, 0, b), 1)
             for a, b in segments]
    assert cell._get_border_stroke(rules, direction).width == expected


def test_border_style_is_independent_of_painted_length():
    cell = CellStructure((0, 0, 100, 100))
    base = stroke((0, 0, 100, 0), 1.5)
    thin = stroke((0, 0, 100, 0), 0.5)
    assert cell._get_border_stroke([base, thin]) is base
    thin.color = 0xFF0000
    assert cell._get_border_stroke([base, thin]).width == 0
    guide = stroke((0, 0, 100, 0), 0)
    assert cell._get_border_stroke([guide, base]).width == 0
    assert cell._get_border_stroke([stroke((0, 0, 50, 0)), guide]).width == 0


@pytest.mark.parametrize("side", ["top", "bottom", "left", "right"])
def test_nested_segments_do_not_create_reversed_or_overlapping_gaps(side):
    from pdf2docx.common.Element import Element
    from pdf2docx.shape.Shapes import Shapes

    outer = Element().update_bbox((0, 0, 100, 100))
    position = 0 if side in {"top", "left"} else 100
    horizontal = side in {"top", "bottom"}
    pieces = [(20, 40), (0, 80), (95, 100)]
    borders = Shapes([stroke((a, position, b, position) if horizontal else (position, a, position, b), 0)
                      for a, b in pieces])
    TableStructure._check_outer_strokes(outer, {position: borders}, side, 6)
    assert len(borders) == 4
    added = borders[-1]
    assert ((added.x0, added.x1) if horizontal else (added.y0, added.y1)) == (80, 95)


def test_duplicate_partial_rule_never_becomes_a_full_word_border():
    with fitz.open() as pdf:
        page = pdf.new_page(width=300, height=300)
        for x in (40, 140, 240):
            page.draw_line((x, 80), (x, 140))
        for y in (80, 140):
            page.draw_line((40, y), (240, y))
        page.draw_line((140, 110), (240, 110))
        for _ in range(2):
            page.draw_line((40, 110), (90, 110))
        for i, name in enumerate(("City", "Total", "Austin", "483")):
            page.insert_text((50 + 100 * (i % 2), 99 + 30 * (i // 2)), name, fontsize=9)
        data = pdf.tobytes()
    out = BytesIO()
    with Converter(stream=data) as cv:
        cv.convert(out)
    [table] = Document(out).tables
    assert not table._tbl.xpath("./w:tr[1]/w:tc[1]/w:tcPr/w:tcBorders/w:bottom/@w:sz")
    assert table._tbl.xpath("./w:tr[1]/w:tc[2]/w:tcPr/w:tcBorders/w:bottom/@w:sz")
