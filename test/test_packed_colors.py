"""Packed PDF colors can include a signed alpha byte in old layouts."""

from io import BytesIO

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.common.share import RectType, rgb24, rgb_component, rgb_value
from pdf2docx.shape.Shape import Fill
from pdf2docx.table.TableBlock import TableBlock
from pdf2docx.text.TextSpan import TextSpan


@pytest.mark.parametrize("packed,expected", [
    (-16777216, [0, 0, 0]), (-1, [255, 255, 255]), (-65536, [255, 0, 0]),
    (0xFF102034, [16, 32, 52]), (0x80102034, [16, 32, 52]),
    (0x00102034, [16, 32, 52]), (0x000001, [0, 0, 1]),
])
def test_signed_and_unsigned_channels(packed, expected):
    assert rgb_component(packed) == expected
    assert rgb24(packed) == int.from_bytes(expected, "big")
    assert Fill({"color": packed}).color == rgb24(packed)
    assert TextSpan({"color": packed}).store()["color"] == rgb24(packed)


@pytest.mark.parametrize("channels,packed", [
    ((1.2, -0.1, 0.5), 0xFF007F), ((0.0, 1.02, 1.02), 0x00FFFF),
    ((0.0, 0.0, -0.2), 0x000000), ((1.4,), 0xFFFFFF),
    ((0.0, 1.0, 1.0, 0.0), 0xFF0000), ((0.5,), 0x7F7F7F),
])
def test_each_channel_stays_within_one_byte(channels, packed):
    assert rgb_value(channels) == packed


@pytest.mark.parametrize("packed,expected", [
    (-16777216, "000000"), (-65536, "FF0000"), (0xFF13465A, "13465A"),
])
@pytest.mark.parametrize("restore", [False, True])
def test_mupdf_signed_text_color_survives_page_render(monkeypatch, packed, expected, restore):
    with fitz.open() as pdf:
        page = pdf.new_page(width=380, height=210)
        page.insert_text((36, 60), "Page with color")
        page.insert_text((36, 120), "Keep this line too.")
        data = pdf.tobytes()

    original = fitz.Page.get_text

    def packed_colors(page, *args, **kwargs):
        result = original(page, *args, **kwargs)
        if args and args[0] == "rawdict":
            for block in result["blocks"]:
                for line in block.get("lines", []):
                    for span in line["spans"]:
                        span["color"] = packed
        return result

    monkeypatch.setattr(fitz.Page, "get_text", packed_colors)
    out = BytesIO()
    with Converter(stream=data) as converter:
        if restore:
            converter.parse()
            layout = converter.store()
            # Reproduce the color values in a layout serialized by a previous version.
            for section in layout["pages"][0]["sections"]:
                for column in section["columns"]:
                    for block in column["blocks"]:
                        for line in block["lines"]:
                            for span in line["spans"]:
                                span["color"] = packed
            converter.restore(layout)
            converter.make_docx(out)
        else:
            converter.convert(out)
        assert converter.skipped_pages == ()
    body = Document(out).element.body
    assert body.xpath(".//w:t/text()") == ["Page with color", "Keep this line too."]
    assert body.xpath(".//w:rPr/w:color/@w:val") == [expected, expected]


def test_decorations_shading_and_borders_use_six_digits():
    doc = Document()
    span = TextSpan({
        "text": "Color", "color": -16777216, "font": "Arial",
        "style": [
            {"type": RectType.HIGHLIGHT.value, "color": 0xFF213749},
            {"type": RectType.UNDERLINE.value, "color": -65536},
        ],
    })
    span.make_docx(doc.add_paragraph())
    raw = {
        "bbox": (20, 20, 90, 40), "bg_color": -16777216,
        "border_width": (1,) * 4, "border_color": (0xFF112233,) * 4,
    }
    block = TableBlock({"rows": [{"height": 20, "cells": [raw]}]})
    block.make_docx(doc.add_table(1, 1))
    out = BytesIO()
    doc.save(out)
    body = Document(out).element.body
    assert body.xpath(".//w:rPr/w:shd/@w:fill") == ["213749"]
    assert body.xpath(".//w:rPr/w:u/@w:color") == ["ff0000"]
    assert body.xpath(".//w:tcPr/w:shd/@w:fill") == ["000000"]
    assert body.xpath(".//w:tcBorders/*/@w:color") == ["112233"] * 4
