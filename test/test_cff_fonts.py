"""Embedded compact font names should resolve without losing PDF face matching."""

from io import BytesIO

from docx import Document
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.t2CharStringPen import T2CharStringPen
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.font.Fonts import Fonts


def compact_font(family, full):
    """Build an original CFF dictionary with one empty glyph, without OpenType tables."""
    builder = FontBuilder(1000, isTTF=False)
    builder.setupGlyphOrder([".notdef"])
    info = {"FamilyName": family, "FullName": full}
    glyph = T2CharStringPen(500, None).getCharString()
    builder.setupCFF("ExampleText-Regular", info, {".notdef": glyph}, {})
    return builder.font["CFF "].compile(builder.font)


@pytest.mark.parametrize("family, full, expected", [
    ("Example Text", "Example Text Graded", "Example Text"),
    ("Example Text", "Example Text", "Example Text"),
    ("Computer Modern", "CMMI8", ""),
    ("Example", "Example2", ""),
    ("A" * 128, "A" * 128, ""),
    ("Bad\x01Font", "Bad\x01Font", ""),
    ("", "", ""),
])
def test_cff_family_requires_a_matching_full_name(family, full, expected):
    assert Fonts._cff_family(compact_font(family, full), "Example") == expected


@pytest.mark.parametrize("name", ["Times", "Helvetica", "Courier", "Symbol", "ZapfDingbats"])
def test_keep_base_family_instead_of_embedded_substitute(name):
    assert not Fonts._cff_family(compact_font("Other", "Other Regular"), name)


@pytest.mark.parametrize("overrides,expected", [
    ({}, "Example Text"),
    ({"Example Text": "Custom family"}, "Custom family"),
    ({"ExampleText": "Previous alias"}, "Previous alias"),
    ({"ExampleText-Bold": "Exact face", "Example Text": "Family"}, "Exact face"),
])
def test_cff_face_matching_and_user_overrides(monkeypatch, overrides, expected):
    data = compact_font("Example Text", "Example Text Bold")
    with fitz.open() as doc:
        page = doc.new_page()
        page.insert_text((35, 55), "Headline", fontname="hebo")
        source = doc.tobytes()
    original = fitz.Page.get_text

    def get_text(page, *args, **kwargs):
        result = original(page, *args, **kwargs)
        if args and args[0] == "rawdict":
            result["blocks"][0]["lines"][0]["spans"][0]["font"] = "ExampleText-Bold"
        return result

    monkeypatch.setattr(fitz.Page, "get_text", get_text)
    monkeypatch.setattr(fitz.Document, "extract_font", lambda *_: ("ABCDEF+ExampleText-Bold", "cff", "", data))
    output = BytesIO()
    with Converter(stream=source) as cv:
        [font] = Fonts.extract(cv.fitz_doc)
        assert font.descriptor == "EXAMPLETEXT" and font.name == "Example Text"
        cv.convert(output, font_substitutions=overrides)
    [run] = [r for p in Document(output).paragraphs for r in p.runs if r.text]
    assert run.text == "Headline" and run.bold
    assert run.font.name == expected
