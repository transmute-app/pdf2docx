"""Full-width row shading should survive across PDF page margins."""

from io import BytesIO

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter


def _source(bounds, annotation=False, cell_color=False, merge=False):
    with fitz.open() as pdf:
        page = pdf.new_page(width=440, height=320)
        if annotation:
            marker = page.add_highlight_annot(fitz.Rect(bounds))
            marker.set_colors(stroke=(1, 1, 0))
            marker.update()
        else:
            page.draw_rect(bounds, fill=(1, 1, 0), color=None)
        if cell_color:
            page.draw_rect((170, 120, 270, 170), fill=(0, 1, 1), color=None)
        for x in (70, 170, 270, 370):
            if merge and x == 170:
                page.draw_line((x, 70), (x, 120))
                page.draw_line((x, 170), (x, 220))
            else:
                page.draw_line((x, 70), (x, 220))
        for y in (70, 120, 170, 220):
            page.draw_line((70, y), (370, y))
        for i, value in enumerate("ABCDEFGHI"):
            if merge and i == 4:
                continue
            page.insert_text((80 + i % 3 * 100, 98 + i // 3 * 50), value)
        return pdf.tobytes()


def _colors(data):
    out = BytesIO()
    with Converter(stream=data) as pdf:
        pdf.convert(out)
    table, = Document(out).tables
    assert len(table.rows) == 3 and len(table.columns) == 3
    assert table.cell(1, 0).text == "D"
    return [row._tr.xpath("./w:tc/w:tcPr/w:shd/@w:fill") for row in table.rows]


@pytest.mark.parametrize("annotation", [False, True])
def test_full_width_fill_stays_inside_one_row(annotation):
    data = _source((0, 120, 440, 170), annotation=annotation)
    assert _colors(data) == [[], ["FFFF00"] * 3, []]


def test_merged_cell_and_margin_overhang():
    data = _source((55, 120, 370, 170), merge=True)
    assert _colors(data) == [[], ["FFFF00"] * 2, []]


def test_one_marker_can_shade_two_rows():
    assert _colors(_source((0, 70, 440, 170))) == [["FFFF00"] * 3, ["FFFF00"] * 3, []]


def test_specific_cell_fill_takes_precedence():
    data = _source((0, 120, 440, 170), cell_color=True)
    assert _colors(data) == [[], ["FFFF00", "00FFFF", "FFFF00"], []]


@pytest.mark.parametrize("rect", [(0, 0, 440, 320), (0, 125, 440, 148), (0, 120, 69, 170)])
def test_page_background_or_partial_highlights_do_not_shade_the_row(rect):
    assert _colors(_source(rect)) == [[], [], []]
