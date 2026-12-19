"""Word boundaries in Chrome/Skia and in justified or restyled text."""

from io import BytesIO

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.text.Line import Line


def chrome_pdf():
    # Adapted from the minimal reproducer in ArtifexSoftware/pdf2docx#379.
    with fitz.open() as pdf:
        page = pdf.new_page()
        page.insert_text((65, 80), "font")
        font = page.get_fonts()[0][4]
        marker = "/Span <</ActualText <FEFF200B>>> BDC ( ) Tj EMC"
        ops = []
        x = 65
        for word in ("Chrome", "marks", "spaces", "as", "zero", "width"):
            ops.append(
                f"BT /{font} 11 Tf 1 0 0 1 {x} 706 Tm {marker} 0 0 Td ({word}) Tj {marker} ET"
            )
            x += fitz.get_text_length(word + " ", fontsize=11)
        ops.append(f"BT /{font} 11 Tf 65 540 Td /Span <</ActualText <FEFF00660069>>> BDC (X) Tj EMC ET")
        pdf.update_stream(page.get_contents()[0], "\n".join(ops).encode())
        return pdf.tobytes()


def test_skia_words_and_unrelated_actual_text():
    output = BytesIO()
    with Converter(stream=chrome_pdf()) as converter:
        converter.convert(output, raw_exceptions=True)
    assert [p.text for p in Document(output).paragraphs if p.text] == [
        "Chrome marks spaces as zero width", "fi"
    ]


def span(text, x, *, width=3, **settings):
    chars = []
    start = x
    for c in text:
        delta = width if c == "\u200b" else 5
        chars.append({"c": c, "origin": (x, 20), "bbox": (x, 10, x + delta, 20)})
        x += delta
    return dict(chars=chars, bbox=(start, 10, x, 20), size=10, **settings)


def test_standalone_space_between_styled_words_round_trips():
    line = Line({"spans": [span("\u200ba\u200b", 10), span(" ", 16),
                           span("\u200bb\u200b", 21, flags=16)]})
    assert line.text == "a b"
    assert line.spans[-1].flags == 16
    assert Line(line.store()).text == line.text


@pytest.mark.parametrize("left, right", [("a", "b"), ("a ", "b"), ("a", " b")])
def test_justified_span_boundaries(left, right):
    line = Line({"spans": [span(" ", 5), span(left, 10), span(" ", 20),
                           span(" ", 25), span(right, 30), span(" ", 40)]})
    assert line.text == "a b"
    assert line.bbox.x0 == 10
    assert line.bbox.x1 <= 40


@pytest.mark.parametrize("text", ["a\u200b b", "a\u200b\u200b b", "a \u200bb", "a\u200bb", "a\u200b\u200bb"])
def test_no_duplicate_spaces(text):
    assert Line({"spans": [span(text, 10)]}).text == "a b"


@pytest.mark.parametrize("text", ["ไทย\u200bภาษา", "中\u200b文", "a\u200bb"])
def test_genuine_zero_width_breaks(text):
    assert Line({"spans": [span(text, 10, width=0)]}).text == text


def test_non_horizontal_text_unchanged():
    text = "a\u200bb"
    assert Line({"dir": (0, -1), "spans": [span(text, 10)]}).text == text


def test_styled_spaces_are_kept():
    assert Line({"spans": [span(" ", 10, style=[{"type": 1}])]}).text == " "


def test_trim_both_ends():
    line = Line({"spans": [span("   a", 10), span("b   ", 30)]})
    assert line.strip()
    assert line.text == " ab "
    assert not line.strip()
