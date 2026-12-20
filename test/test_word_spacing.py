"""Word boundaries in Chrome/Skia and in justified or restyled text."""

from io import BytesIO
import re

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


@pytest.mark.parametrize("words", ["אבג דהו זחט", "القط يأكل الحليب"])
def test_skia_markers_between_right_to_left_words(words):
    with fitz.open() as pdf:
        page = pdf.new_page()
        page.insert_htmlbox((40, 50, 400, 120), f'<div dir="rtl">{words}</div>')
        # Tag just the two space glyphs in the HTML form as zero-width breaks.
        for xref in range(1, pdf.xref_length()):
            if pdf.xref_get_key(xref, "Subtype")[1] != "/Form":
                continue
            stream = pdf.xref_stream(xref)
            tagged = re.sub(rb"(\[<0001>\]\s*TJ)", rb"/Span <</ActualText <FEFF200B>>> BDC \1 EMC", stream)
            if tagged != stream:
                pdf.update_stream(xref, tagged)
        source = pdf.tobytes()
    output = BytesIO()
    with Converter(stream=source) as converter:
        assert converter.fitz_doc[0].get_text().count("\u200b") == 2
        converter.convert(output)
    assert "".join(p.text for p in Document(output).paragraphs) == words


@pytest.mark.parametrize("before, after", [("a\u200b", "b"), ("a", "\u200bb")])
def test_inline_picture_breaks_a_run_of_text(before, after):
    picture = {"image": b"", "bbox": (25, 10, 45, 20)}
    line = Line({"spans": [span(before, 10), picture, span(after, 50)]})
    assert line.text == "a<image>b"


@pytest.mark.parametrize("left, right", [("א", "ב"), ("x", "y")])
def test_repositioned_marker_without_an_actual_gap(left, right):
    line = Line({"spans": [span(left, 20), span("\u200b", 17), span(right, 15)]})
    assert line.text == left + right


def test_missing_origins_do_not_infer_a_space():
    last = span("b", 25)
    del last["chars"][0]["origin"]
    line = Line({"spans": [span("a\u200b", 10), last]})
    assert line.text == "ab"
