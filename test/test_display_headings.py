"""Display type and a short byline need different line heights in Word."""

from io import BytesIO

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter


@pytest.mark.parametrize("title_first", [False, True])
def test_headline_is_separate_from_smaller_text(title_first):
    with fitz.open() as pdf:
        page = pdf.new_page(width=500, height=250)
        lines = [("Regional news", 42), ("By Robin Lee", 10)]
        if not title_first:
            lines.reverse()
        y = 30
        for text, size in lines:
            y += size
            page.insert_text((50, y), text, fontsize=size)
            y += 7
        heights = {
            span["text"]: fitz.Rect(span["bbox"]).height
            for block in page.get_text("dict")["blocks"]
            for line in block["lines"] for span in line["spans"]
        }
        source = pdf.tobytes()

    out = BytesIO()
    with Converter(stream=source) as converter:
        converter.convert(out)
    paragraphs = [p for p in Document(out).paragraphs if p.text]
    assert [p.text for p in paragraphs] == [text for text, _ in lines]
    for p, (text, size) in zip(paragraphs, lines):
        assert p.paragraph_format.line_spacing.pt == pytest.approx(heights[text], abs=0.2)
        assert p.runs[0].font.size.pt == size


def test_mixed_sizes_on_one_baseline_stay_in_the_same_paragraph():
    with fitz.open() as pdf:
        page = pdf.new_page()
        page.insert_text((48, 92), "News", fontsize=32)
        page.insert_text((133, 92), "Today", fontsize=12)
        source = pdf.tobytes()
    out = BytesIO()
    with Converter(stream=source) as converter:
        converter.convert(out, parse_stream_table=False)
    paragraph, = [p for p in Document(out).paragraphs if p.text]
    assert "News" in paragraph.text and "Today" in paragraph.text
