"""Formatting must survive a round trip through a WordprocessingML reader."""

from io import BytesIO

from docx import Document
from docx.oxml.ns import qn
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.common import docx
from pdf2docx.text.TextSpan import TextSpan


def test_superscript_is_encoded_only_on_the_exponent():
    with fitz.open() as pdf:
        page = pdf.new_page(width=400, height=240)
        page.insert_text((40, 100), "x", fontsize=14)
        page.insert_text((47, 95), "2", fontsize=9)
        page.insert_text((53, 100), " + y", fontsize=14)
        data = pdf.tobytes()
    out = BytesIO()
    with Converter(stream=data) as converter:
        converter.convert(out)
    runs = [r for p in Document(out).paragraphs for r in p.runs if r.text.strip()]
    assert "".join(r.text for r in runs) == "x2 + y"
    assert [r.text for r in runs if r.font.superscript] == ["2"]


@pytest.mark.parametrize("size, width", [(10.2, "102"), (10.8, "98"), (11, None)])
def test_scale_and_signed_character_spacing_use_integer_units(size, width):
    paragraph = Document().add_paragraph()
    span = TextSpan({"text": "abc", "size": size, "font": "Arial", "char_spacing": -0.17})
    span.make_docx(paragraph)
    props = paragraph.runs[0]._r.rPr
    assert props.xpath("./w:spacing/@w:val") == ["-3"]
    assert props.xpath("./w:w/@w:val") == ([] if width is None else [width])


@pytest.mark.parametrize("factor, expected", [(0.001, "1"), (1.0051, "101"), (10, "600")])
def test_repeated_scaling_updates_the_same_property(factor, expected):
    run = Document().add_paragraph().add_run("size")
    for value in (1, factor):
        docx.set_char_scaling(run, value)
        docx.set_char_spacing(run, value)
    assert run._r.rPr.xpath("./w:w/@w:val") == [expected]
    assert run._r.rPr.xpath("./w:spacing/@w:val") == [str(round(factor * 20))]


def test_paragraph_mark_and_script_spacing_are_ordered_and_unique():
    p = Document().add_paragraph()
    for _ in range(2):
        docx.reset_paragraph_format(p)
        docx.set_hidden_property(p)
    props = p._p.pPr
    assert not p._p.xpath("./w:rPr")
    assert props.xpath("./w:rPr/w:vanish/@w:val") == ["1"]
    assert [e.tag for e in props] == [
        qn(f"w:{name}") for name in
        ("widowControl", "autoSpaceDE", "autoSpaceDN", "spacing", "ind", "rPr")
    ]
