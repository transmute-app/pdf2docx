"""Printers' registration marks stay at page coordinates outside the editable text."""

from io import BytesIO

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.image.PrinterMarks import extract_printer_marks


def proof(*, filled=False, omit=False, extra=False, rotation=0):
    with fitz.open() as doc:
        page = doc.new_page(width=420, height=540)
        for x, dx in [(32, -1), (388, 1)]:
            for y, dy in [(32, -1), (508, 1)]:
                if omit and dx == dy == 1:
                    continue
                for end in ((x + dx * 18, y), (x, y + dy * 18)):
                    if filled:
                        rect = fitz.Rect((x, y), end).normalize() + (-0.5, -0.5, 0.5, 0.5)
                        page.draw_rect(rect, color=None, fill=(0, 0, 0))
                    else:
                        page.draw_line((x, y), end, width=0.5)
        for i in range(8):
            page.draw_rect((52 + i * 10, 14, 62 + i * 10, 24), color=None, fill=(i / 8, 0, 1))
        for x in (23, 397):
            page.draw_circle((x, 270), 5)
        if extra:
            page.insert_text((160, 24), "Printer ID")
        page.insert_text((62, 120), "Body text")
        page.set_rotation(rotation)
        return doc.tobytes()


@pytest.mark.parametrize("filled", [True, False])
@pytest.mark.parametrize("mode", ["direct", "batched", "restored"])
def test_print_marks_outside_flow(mode, filled):
    out = BytesIO()
    with Converter(stream=proof(filled=filled)) as converter:
        if mode == "batched":
            converter.convert_batched(out)
        elif mode == "restored":
            converter.parse()
            converter.restore(converter.store())
            converter.make_docx(out)
        else:
            converter.convert(out)
    document = Document(out)
    assert len(document.sections) == 1
    assert not document.tables
    assert [p.text for p in document.paragraphs if p.text] == ["Body text"]
    assert document.element.body.xpath(".//wp:anchor/wp:positionV/@relativeFrom") == ["page"] * 4


def test_no_artwork_in_text_only_mode():
    out = BytesIO()
    with Converter(stream=proof()) as converter:
        converter.convert(out, ignore_images=True)
    doc = Document(out)
    assert not doc.tables
    assert not doc.element.body.xpath(".//w:drawing")
    assert doc.element.body.xpath(".//w:t/text()") == ["Body text"]


@pytest.mark.parametrize("options", [{"omit": True}, {"rotation": 90}])
def test_uncertain_boundaries_keep_the_drawings(options):
    with fitz.open(stream=proof(**options), filetype="pdf") as doc:
        page = doc[0]
        paths = page.get_cdrawings()
        assert extract_printer_marks(page, paths, [], [], [], {}) == (paths, [])


def test_leave_a_strip_with_printed_text_alone():
    with Converter(stream=proof(extra=True)) as converter:
        converter.parse()
        images = converter.pages[0].float_images
        assert len(images) == 3
        assert all(i.bbox.y0 > 32 for i in images)
        assert "Printer ID" in str(converter.store())
