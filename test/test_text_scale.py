"""Horizontal scale is a Word setting and must not affect PDF geometry."""

from io import BytesIO

from docx import Document
from docx.oxml.ns import qn
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.text.TextSpan import TextSpan


@pytest.fixture
def report(tmp_path):
    path = tmp_path / "input.pdf"
    with fitz.open() as pdf:
        page = pdf.new_page(width=300, height=200)
        page.insert_text((40, 60), "Revenue", fontsize=12)
        pdf.save(path)
    return path


@pytest.mark.parametrize("mode", ["regular", "restored", "batched", "worker"])
def test_text_width_changes_only_horizontal_scale(report, tmp_path, mode):
    out = tmp_path / "report.docx"
    with Converter(report) as converter:
        if mode == "restored":
            converter.parse(text_scale=0.98)
            layout = converter.store()
            with Converter(report) as restored:
                restored.restore(layout)
                restored.make_docx(out)
        elif mode == "batched":
            converter.convert_batched(out, text_scale=0.98)
        else:
            converter.convert(out, text_scale=0.98, multi_processing=mode == "worker", cpu_count=1)
        ordinary = BytesIO()
        converter.convert(ordinary)
    doc, normal = Document(out), Document(ordinary)
    assert not normal.element.body.xpath(".//w:rPr/w:w")
    assert doc.element.body.xpath(".//w:rPr/w:w/@w:val") == ["98"]
    assert doc.element.body.xpath(".//w:sz/@w:val") == ["24"]
    assert doc.sections[0].left_margin == normal.sections[0].left_margin
    assert doc.sections[0].page_width == normal.sections[0].page_width
    assert [e.text for e in doc.element.body.iter(qn("w:t"))] == ["Revenue"]


@pytest.mark.parametrize("value", [0.009, 0, -1, 6.1, float("nan"), float("inf"), True, "98%"])
def test_invalid_text_scale_is_rejected(report, value):
    with Converter(report) as converter:
        with pytest.raises((ValueError, TypeError), match="text_scale"):
            converter.convert(text_scale=value)
        assert not converter.pages
    assert not report.with_suffix(".docx").exists()


def test_scaling_composes_with_font_size_rounding():
    p = Document().add_paragraph()
    TextSpan({"font": "Times", "size": 10.2, "text": "A", "text_scale": 0.95}).make_docx(p)
    assert p._p.xpath(".//w:sz/@w:val") == ["20"]
    assert p._p.xpath(".//w:rPr/w:w/@w:val") == ["97"]
