"""Protect short single-line text in fixed-height Word table rows."""

from io import BytesIO

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter


def labels(text, *, width=38, x=2, stretch=0.64, face="helv", marker=None):
    with fitz.open() as pdf:
        p = pdf.new_page(width=340, height=280)
        for left in (28, 180, 180 + width):
            p.draw_line((left, 90), (left, 130), width=0.4)
        for y in (90, 110, 130):
            p.draw_line((28, y), (180 + width, y), width=0.4)
        p.insert_text((30, 104), "Current period")
        p.insert_text((30, 124), "Closing balance")
        anchor = fitz.Point(180 + x, 104)
        p.insert_text(anchor, text, fontsize=12, fontname=face, morph=(anchor, fitz.Matrix(stretch, 1)))
        if marker:
            marker_x = anchor.x + stretch * fitz.get_text_length(text, fontname=face, fontsize=12)
            p.insert_text((marker_x, 100), marker, fontsize=6)
        p.insert_text((182, 124), "42", fontsize=10)
        return pdf.tobytes()


@pytest.mark.parametrize(("text", "face", "width", "expected"), [
    ("1,386,634", "helv", 38, 88),
    ("Expenses", "hebo", 38, 84),
    ("More than", "tiro", 38, 94),
    ("Expenses", "cour", 38, 81),
    (" 2 years but", "helv", 47, 93),
])
def test_short_condensed_text_fits_single_cell_and_round_trips(text, face, width, expected):
    data = labels(text, width=width, face=face)
    output = BytesIO()
    with Converter(stream=data) as cv:
        cv.convert(output)
        layout = cv.store()
    restored = BytesIO()
    with Converter(stream=data) as cv:
        cv.restore(layout)
        cv.make_docx(restored)
    for result in (output, restored):
        table = Document(result).tables[0]
        cell = table.cell(0, 1)
        assert cell.text == text
        assert table.cell(1, 1).text == "42"
        assert table.cell(1, 1)._tc.xpath(".//w:w/@w:val") == []
        assert cell._tc.xpath(".//w:w/@w:val") == [str(expected)]


@pytest.mark.parametrize("text", ["1,386,634", "Expenses", "More than"])
def test_use_available_indent_before_changing_character_width(text):
    output = BytesIO()
    with Converter(stream=labels(text, width=47, x=10)) as cv:
        cv.convert(output)
    cell = Document(output).tables[0].cell(0, 1)
    assert cell.text == text
    # The 9.6 pt PDF size rounds to 9.5 pt with the usual 101% compensation.
    assert cell._tc.xpath(".//w:w/@w:val") == ["101"]
    indent = cell._tc.xpath(".//w:ind/@w:left")
    assert 0 < int(indent[0]) < 90


@pytest.mark.parametrize(("width", "scale", "expected"), [
    (58, 1, "101"), (38, 0.75, "76"), (38, 1.05, "106"),
])
def test_do_not_enlarge_or_override_explicit_expansion(width, scale, expected):
    output = BytesIO()
    with Converter(stream=labels("Expenses", width=width)) as cv:
        cv.convert(output, text_scale=scale)
    cell = Document(output).tables[0].cell(0, 1)
    assert cell._tc.xpath(".//w:w/@w:val") == [expected]


@pytest.mark.parametrize(("text", "width"), [("Projected expenses ", 90), ("Revenue ", 48)])
def test_footnote_fits_without_losing_its_superscript(text, width):
    out = BytesIO()
    with Converter(stream=labels(text, width=width, marker="(7)")) as cv:
        cv.convert(out)
    paragraph = Document(out).tables[0].cell(0, 1).paragraphs[0]
    assert paragraph.text == text + "(7)"
    assert [r.text for r in paragraph.runs if r.font.superscript] == ["(7)"]
    widths = [int(w) for w in paragraph._p.xpath(".//w:w/@w:val")]
    assert len(widths) == 2 and max(widths) < 100


@pytest.mark.parametrize(("text", "width"), [
    ("Cloud services in the region", 102),
    ("Estimated costs for maintenance", 121),
])
def test_long_label_keeps_room_for_rounding_to_whole_percentages(text, width):
    out = BytesIO()
    with Converter(stream=labels(text, width=width)) as cv:
        cv.convert(out)
    cell = Document(out).tables[0].cell(0, 1)
    assert cell.text == text
    size = int(cell._tc.xpath(".//w:sz/@w:val")[0]) / 2
    scale = int(cell._tc.xpath(".//w:w/@w:val")[0]) / 100
    assert fitz.get_text_length(text, fontsize=size) * scale <= width - 1
