"""Word paragraph rules in whitespace between text blocks."""

from io import BytesIO

from docx import Document
from docx.oxml.ns import qn
import pymupdf as fitz
import pytest

from pdf2docx import Converter


def source(*, rules=(104,), width=1.25, end=340, color=(0, 0, 1), filled=False):
    with fitz.open() as pdf:
        page = pdf.new_page(width=400, height=420)
        page.insert_text((60, 80), "Above")
        page.insert_text((60, 130), "Below")
        for y in rules:
            if filled:
                page.draw_rect((60, y, end, y + width), color=None, fill=color)
            else:
                page.draw_line((60, y), (end, y), color=color, width=width)
        return pdf.tobytes()


@pytest.mark.parametrize("mode", ["regular", "restored", "batched"])
@pytest.mark.parametrize("filled", [False, True])
def test_native_separator_between_paragraphs(tmp_path, mode, filled):
    data = source(filled=filled)
    output = tmp_path / "rule.docx"
    with Converter(stream=data) as converter:
        if mode == "batched":
            converter.convert_batched(output)
        elif mode == "restored":
            converter.parse()
            with Converter(stream=data) as restored:
                restored.restore(converter.store())
                restored.make_docx(output)
        else:
            converter.convert(output)
    document = Document(output)
    assert not document.tables
    assert not document.inline_shapes
    assert [p.text for p in document.paragraphs if p.text] == ["Above", "Below"]
    border, = document.element.body.xpath(".//w:pBdr/w:top")
    assert border.get(qn("w:color")) == "0000FF"
    assert border.get(qn("w:val")) == "single"
    assert int(border.get(qn("w:sz"))) in (10, 11)
    assert document.paragraphs[-1].paragraph_format.space_before.pt == 0


def test_separator_reuses_existing_whitespace():
    output = BytesIO()
    with Converter(stream=source()) as pdf:
        pdf.convert(output)
        gap = pdf.pages[0].sections[0][0].blocks[-1].before_space
    doc = Document(output)
    paragraph = doc.paragraphs[-2]
    width = int(paragraph._p.xpath("w:pPr/w:pBdr/w:top/@w:sz")[0]) / 8
    fmt = paragraph.paragraph_format
    height = fmt.space_before.pt + fmt.line_spacing.pt + width
    assert abs(height - gap) < 0.2


@pytest.mark.parametrize("settings", [
    {"end": 101}, {"color": (1, 1, 1)}, {"rules": (103, 112)},
    {"rules": (81,)}, {"rules": (61,)}, {"rules": ()},
])
def test_ambiguous_or_decorative_strokes_are_not_separators(settings):
    output = BytesIO()
    with Converter(stream=source(**settings)) as converter:
        converter.convert(output)
    assert not Document(output).element.body.xpath(".//w:pBdr")
