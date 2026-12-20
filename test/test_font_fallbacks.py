"""Regression checks for font substitution and text clipping."""

import pymupdf as fitz
import pytest

from pdf2docx.common.constants import DEFAULT_FONT_NAME
from pdf2docx.common.share import decode
from pdf2docx.text.TextSpan import TextSpan


@pytest.mark.parametrize("width", [16, 120])
def test_unnamed_font_fits_the_original_column(width):
    chars = [
        {"c": c, "origin": (30 + i * width / 4, 65),
         "bbox": (30 + i * width / 4, 35, 30 + (i + 1) * width / 4, 80)}
        for i, c in enumerate("Word")
    ]
    span = TextSpan({
        "bbox": (30, 35, 30 + width, 80), "chars": chars, "font": "Unnamed-01", "size": 18,
    })
    assert span.font == DEFAULT_FONT_NAME
    font = fitz.Font(span.font)
    assert span.size == pytest.approx(min(18, width / font.text_length("Word", fontsize=1)))
    assert (span.bbox.x0, span.bbox.x1) == (30, 30 + width)
    assert span.bbox.height == pytest.approx(span.size, abs=0.11)
    assert tuple(span.cal_bbox()) == pytest.approx(tuple(span.bbox), abs=0.01)
    assert all(c.bbox.y0 == span.bbox.y0 and c.bbox.y1 == span.bbox.y1 for c in span.chars)
    copy = span.intersects(fitz.Rect(0, 0, 200, 100))
    copy.chars[0].c = "C"
    assert copy.text == "Cord" and span.text == "Word"
    assert TextSpan(span.store()).text == "Word"


@pytest.mark.parametrize("name, expected", [
    ("宋体".encode("gbk").decode("latin-1"), "宋体"),
    ("漢字".encode().decode("latin-1"), "漢字"),
    ("Café", "Café"),
    ("楷体", "楷体"),
])
def test_decode_mixed_font_resources(name, expected):
    assert decode(name) == expected
