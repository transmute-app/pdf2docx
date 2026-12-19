"""Keep page creation local as the Word body grows."""

from io import BytesIO

from docx import Document
from docx.document import Document as WordDocument
from docx.enum.section import WD_SECTION
from docx.oxml.ns import qn
from docx.shared import Pt
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.common.docx import first_paragraph_after


def source():
    with fitz.open() as pdf:
        for i in range(10):
            page = pdf.new_page(width=340 + i, height=450)
            if not i or i == 4:
                continue
            page.draw_rect(page.rect, fill=(0.9, 0.9, 0.9), color=None)
            page.draw_circle((90, 70), 23, fill=(1, 0, 0))
            for row in range(5):
                page.insert_text((30, 150 + row * 15), f"Left {i} row {row}")
                page.insert_text((205, 150 + row * 15), f"Right {i} row {row}")
            page.insert_text((30, 245), f"A line that spans both columns on page {i} here.")
        return pdf.tobytes()


@pytest.mark.parametrize("batched", [False, True])
def test_page_rendering_does_not_rescan_all_paragraphs_or_sections(tmp_path, monkeypatch, batched):
    def scan(doc):
        pytest.fail("Rebuilding a list of previous pages during rendering")

    output = tmp_path / "multi.docx" if batched else BytesIO()
    with monkeypatch.context() as patch, Converter(stream=source()) as pdf:
        patch.setattr(WordDocument, "paragraphs", property(scan))
        patch.setattr(WordDocument, "sections", property(scan))
        if batched:
            pdf.convert_batched(output, batch_size=2)
        else:
            pdf.convert(output)
    doc = Document(output)
    assert [section.page_width for section in doc.sections if section.start_type != WD_SECTION.CONTINUOUS] == [
        Pt(340 + i) for i in range(10)
    ]
    assert len(doc.sections) > 10
    assert len(doc.element.body.xpath(".//wp:anchor")) >= 8
    text = "".join(p.text for p in doc.paragraphs)
    assert "Right 9 row 4" in text and "Left 1 row 0" in text


def test_float_anchor_skips_paragraphs_in_tables_and_prior_pages():
    doc = Document()
    previous = doc.add_paragraph("Previous page")
    doc.add_table(1, 1).cell(0, 0).text = "Cell"
    target = doc.add_paragraph("Caption")
    assert first_paragraph_after(doc, None)._p is previous._p
    assert first_paragraph_after(doc, previous._p)._p is target._p
    fallback = first_paragraph_after(doc, target._p)
    assert fallback._p.tag == qn("w:p")
    assert fallback._p.getprevious() is target._p
    assert len(doc.paragraphs) == 3
