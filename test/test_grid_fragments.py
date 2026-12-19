"""Keep table intersections made of separate tiny filled rectangles."""

import io

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.shape.Shape import Fill
from pdf2docx.shape.Shapes import Shapes


def _segmented_table():
    with fitz.open() as doc:
        page = doc.new_page(width=320, height=240)
        xs = (40, 150, 280)
        ys = (60, 110, 160)

        def paint(rect):
            page.draw_rect(rect, color=None, fill=(0, 0, 0))

        # The producer paints 1.6 pt ends separately from the longer rules.
        for y in ys:
            for a, b in zip(xs, xs[1:]):
                for left, right in [(a, a + 1.6), (a + 1.6, b - 1.6), (b - 1.6, b)]:
                    paint((left, y - 0.3, right, y + 0.3))
        for x in xs:
            for a, b in zip(ys, ys[1:]):
                for top, bottom in [(a, a + 1.6), (a + 1.6, b - 1.6), (b - 1.6, b)]:
                    paint((x - 0.3, top, x + 0.3, bottom))

        for x, y, value in ((50, 88, "Item"), (160, 88, "Count"),
                            (50, 138, "Apricots"), (160, 138, "12")):
            page.insert_text((x, y), value)
        return doc.tobytes()


def test_dropped_corners_do_not_split_the_grid():
    word = io.BytesIO()
    with Converter(stream=_segmented_table()) as pdf:
        assert pdf.extract_tables() == [[["Item", "Count"], ["Apricots", "12"]]]
        pdf.make_docx(word)
    table, = Document(word).tables
    assert len(table.rows) == len(table.columns) == 2
    assert table.cell(1, 0).text == "Apricots"
    assert len(table._tbl.xpath(".//w:tcBorders/w:top[@w:val='single']")) == 4


@pytest.mark.parametrize("vertical", [False, True])
def test_rejoin_only_contiguous_pieces_of_the_same_width_and_color(vertical):
    def fill(a, b, width=1, color=0):
        rect = (a, 10, b, 10 + width)
        if vertical:
            rect = rect[1], rect[0], rect[3], rect[2]
        return Fill({"bbox": rect, "color": color})

    rule = fill(30, 80)
    parts = [fill(28, 29), fill(29, 30), fill(80, 81), fill(81, 82, color=2),
             fill(27, 28, width=1.5), fill(82, 83), fill(80, 81), fill(28, 28)]
    Shapes._extend_borders([rule], parts, 2)
    assert rule.bbox == fill(28, 81).bbox


def test_leave_wide_shading_alone():
    shading = Fill({"bbox": (10, 10, 20, 30)})
    corner = Fill({"bbox": (10, 30, 20, 31)})
    Shapes._extend_borders([shading], [corner], 6)
    assert tuple(shading.bbox) == (10, 10, 20, 30)
