"""Prevent Word line wrapping and extra baselines between neighboring pictures."""

from io import BytesIO
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Pt
import pymupdf as fitz
import pytest

from pdf2docx import Converter


def photo_row(caption=True, count=3, background=False):
    with fitz.open() as pdf:
        page = pdf.new_page(width=360, height=250)
        if background:
            page.draw_rect(page.rect, fill=(1, 1, 1), color=None)
        for i in range(count):
            pic = fitz.Pixmap(fitz.csRGB, (0, 0, 100, 80), False)
            pic.clear_with(30 + i * 75)
            x = 20 + 110 * i
            page.insert_image((x, 40, x + 100, 120), stream=pic.tobytes())
        if caption:
            page.insert_text((20, 145), "Sunrise, sunset and moonlight over the valley.")
        return pdf.tobytes()


def positions(paragraph):
    return [
        tuple(int(offset.text) / Pt(1) for offset in anchor.iter(qn("wp:posOffset")))
        for anchor in paragraph._p.iter(qn("wp:anchor"))
    ]


@pytest.mark.parametrize("batched", [False, True])
def test_pictures_share_one_row_without_wrap(batched, tmp_path):
    out = tmp_path / "photos.docx"
    with Converter(stream=photo_row()) as converter:
        if batched:
            converter.convert_batched(out, parse_stream_table=False)
        else:
            converter.convert(out, parse_stream_table=False)
    doc = Document(out)
    [row] = [p for p in doc.paragraphs if positions(p)]
    assert positions(row) == [(20, 40), (130, 40), (240, 40)]
    assert row.paragraph_format.line_spacing == Pt(80)
    assert not doc.inline_shapes
    assert doc.paragraphs[-1].text.startswith("Sunrise, sunset")
    assert len(list(doc.part.package.image_parts)) == 3


@pytest.mark.parametrize("background", [False, True])
def test_tiled_slide_uses_page_coordinates_after_restore(background):
    data = photo_row(caption=False, background=background)
    with Converter(stream=data) as converter:
        converter.parse()
        layout = converter.store()
    out = BytesIO()
    with Converter(stream=data) as converter:
        converter.restore(layout)
        converter.make_docx(out)
    doc = Document(out)
    [row] = doc.paragraphs
    assert positions(row) == [(20, 40), (130, 40), (240, 40)]
    assert row.paragraph_format.line_spacing < Pt(2)


@pytest.mark.parametrize("page, count", [(1, 1), (7, 3)])
def test_solid_slide_background_does_not_create_tables(page, count):
    out = BytesIO()
    source = Path(__file__).parent / "samples" / "demo-issue-346.pdf"
    with Converter(source) as converter:
        converter.convert(out, pages=[page])
    doc = Document(out)
    assert not doc.tables
    assert not doc.inline_shapes
    assert len(doc.element.body.xpath(".//wp:anchor")) == count


def test_standalone_picture_keeps_its_inline_layout():
    out = BytesIO()
    with Converter(stream=photo_row(count=1)) as converter:
        converter.convert(out)
    doc = Document(out)
    assert len(doc.inline_shapes) == 1
    assert not any(positions(p) for p in doc.paragraphs)


def test_inline_pictures_do_not_escape_a_table_cell():
    with Converter(stream=photo_row()) as converter:
        converter.parse(parse_stream_table=False)
        row = converter.pages[0].sections[0][0].blocks[0]
        doc = Document()
        cell = doc.add_table(rows=1, cols=1).cell(0, 0)
        paragraph = cell.paragraphs[0]
        row.make_docx(paragraph)
        assert len(paragraph._p.xpath(".//wp:inline")) == 3
        assert not positions(paragraph)
