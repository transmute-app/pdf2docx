"""Consistency of PDF column assignment across uneven rows."""

from io import BytesIO
from pathlib import Path

from docx import Document
from docx.shared import Pt
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.page.RawPage import RawPage


def newspaper(full_width=False):
    with fitz.open() as pdf:
        page = pdf.new_page(width=500, height=550)
        for i in range(8):
            for col, x in enumerate([35, 270]):
                label = f"{'East' if col else 'West'} weekly report for row number {i}"
                if i == 2 and col == 0:
                    label = "End."
                if i == 4 and col == 1:
                    label = "Yes."
                if i == 5 and col == 0:
                    continue
                if i == 6 and col == 1:
                    page.insert_text((x, 70 + 16 * i), "Split")
                    page.insert_text((x + 74, 70 + 16 * i), "run")
                    continue
                page.insert_text((x, 70 + 16 * i), label)
        if full_width:
            page.insert_text(
                (35, 220),
                "A line of text that extends across the middle of the page and closes the column layout",
            )
        return pdf.tobytes()


@pytest.mark.parametrize("full_width", [False, True])
def test_short_lines_remain_in_their_columns(full_width):
    out = BytesIO()
    with Converter(stream=newspaper(full_width)) as converter:
        converter.convert(out)
        sections = converter.pages[0].sections
        assert [s.num_cols for s in sections] == ([2, 1] if full_width else [2])
        left, right = sections[0]
        assert left.bbox.x1 == right.bbox.x0
        assert left.bbox.x1 > 180
        assert left.bbox.x1 < 270
        assert left.bbox.y0 == right.bbox.y0
    text = " ".join(e.text for e in Document(out).element.body.xpath(".//w:t"))
    assert (
        text.index("End.")
        < text.index("West weekly report for row number 7")
        < text.index("East weekly report for row number 0")
    )
    assert text.index("Yes.") < text.index("Split") < text.index("run")
    if full_width:
        assert text.index("run") < text.index("A line of text")


def test_gap_after_a_logo_precedes_both_columns():
    source = Path(__file__).parent / "samples" / "demo-section-spacing.pdf"
    out = BytesIO()
    with Converter(source) as pdf:
        pdf.convert(out)
        sections = pdf.pages[0].sections
        assert [s.num_cols for s in sections] == [1, 2, 1]
        gap = sections[1].before_space
    doc = Document(out)
    [logo] = [p for p in doc.paragraphs if p._p.xpath(".//wp:inline")]
    assert gap > 20
    assert logo.paragraph_format.space_after == Pt(gap)


def test_gutter_can_narrow_but_never_cross_a_spanning_word():
    class Box:
        def __init__(self, x0, x1):
            self.bbox = fitz.Rect(x0, 0, x1, 10)

    assert RawPage._extend_gutter((205, 290), [Box(0, 220), Box(275, 500)]) == (
        220,
        275,
    )
    assert RawPage._extend_gutter((205, 290), [Box(0, 400)]) is None
    assert RawPage._column_gutter([Box(-50, 0), Box(100, 250)], 50, 300) is None
    assert RawPage._column_gutter([Box(0, 60), Box(100, 150)], 0, 500) is None
