"""A white rectangle behind the page must not change margins and paragraph rules."""

from io import BytesIO

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter


def letter(*, background=True, color=(1, 1, 1), inset=0):
    with fitz.open() as doc:
        page = doc.new_page(width=500, height=640)
        if background:
            page.draw_rect(page.rect + (inset, inset, -inset, -inset), color=None, fill=color)
        page.insert_text((185, 112), "Reference 104")
        page.draw_rect((72, 128, 428, 129.5), color=None, fill=(1, 0, 0))
        page.insert_text((100, 174), "Body of the letter")
        return doc.tobytes()


@pytest.mark.parametrize("inset", [0, -3])
def test_background_does_not_hide_letterhead_rule(inset):
    with Converter(stream=letter(background=False)) as plain:
        plain.parse()
        expected = plain.pages[0].margin

    output = BytesIO()
    with Converter(stream=letter(inset=inset)) as painted:
        painted.convert(output)
        assert painted.pages[0].margin == expected
        assert painted.pages[0].margin[0] == 72
    body = Document(output).element.body
    assert body.xpath(".//w:pBdr/w:top/@w:color") == ["FF0000"]
    assert body.xpath(".//w:t/text()") == ["Reference 104", "Body of the letter"]


@pytest.mark.parametrize("options, left", [({"color": (1, 1, 0.9)}, 0), ({"inset": 2}, 2)])
def test_preserve_colored_pages_and_partial_fills(options, left):
    with Converter(stream=letter(**options)) as converter:
        converter.parse()
        assert converter.pages[0].margin[0] == left


def test_equivalent_blank_pages():
    with fitz.open() as doc:
        doc.new_page(width=400, height=540)
        second = doc.new_page(width=400, height=540)
        second.draw_rect(second.rect, color=None, fill=(1, 1, 1))
        with Converter(stream=doc.tobytes()) as converter:
            converter.parse()
            assert converter.pages[0].margin == converter.pages[1].margin
