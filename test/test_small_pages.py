"""Blank labels and receipts still need usable space inside their margins."""

from io import BytesIO
import json

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter


@pytest.fixture
def blanks():
    with fitz.open() as pdf:
        pdf.new_page(width=120, height=100)
        pdf.new_page(width=612, height=792)
        pdf.new_page(width=100.5, height=420).set_rotation(90)
        page = pdf.new_page(width=165, height=138)
        page.draw_rect(page.rect, color=None, fill=(1, 1, 1))
        pdf.new_page(width=120, height=100)
        return pdf.tobytes()


@pytest.mark.parametrize("mode", ["regular", "batched", "workers", "restored"])
def test_blank_sections_have_room_to_type(blanks, mode):
    output = BytesIO()
    with Converter(stream=blanks) as converter:
        if mode == "batched":
            converter.convert_batched(output, batch_size=2)
        elif mode == "restored":
            converter.parse()
            converter.restore(json.loads(json.dumps(converter.store())))
            converter.make_docx(output)
        else:
            converter.convert(output, multi_processing=mode == "workers", cpu_count=2)

        if mode != "batched":
            for page in converter.pages:
                left, top, right, bottom = page.working_bbox
                assert right - left >= page.width / 2
                assert bottom - top >= page.height / 2

    sections = Document(output).sections
    assert len(sections) == 5
    for section, (width, height, x, y) in zip(sections, [
        (120, 100, 30, 25), (612, 792, 72, 72), (420, 100.5, 72, 25.125),
        (165, 138, 41.25, 34.5), (120, 100, 30, 25),
    ]):
        assert (section.page_width.pt, section.page_height.pt) == (width, height)
        assert section.left_margin.pt == section.right_margin.pt == x
        assert section.top_margin.pt == section.bottom_margin.pt == pytest.approx(y, abs=0.03)


def test_restore_repairs_only_impossible_old_defaults(blanks):
    with Converter(stream=blanks) as converter:
        converter.parse()
        layout = converter.store()
        layout["pages"][0]["margin"] = [72] * 4
        layout["pages"][3]["margin"] = [8, 3, 4, 12]
        converter.restore(layout)
        assert converter.pages[0].working_bbox == (30, 25, 90, 75)
        assert converter.pages[3].working_bbox == (8, 4, 162, 126)
