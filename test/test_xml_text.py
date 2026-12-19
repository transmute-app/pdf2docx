"""Preserve the rest of a page when its text contains invalid XML characters."""

from io import BytesIO

from docx import Document
import pymupdf
import pytest

from pdf2docx import Converter
from pdf2docx.text.Char import Char
from pdf2docx.text.TextSpan import TextSpan


@pytest.mark.parametrize(
    "char", ["\x00", "\x0b", "\x1f", "\ufffe", "\uffff", "\ud800", "\udfff"]
)
def test_invalid_characters_in_extracted_and_restored_text(char):
    assert Char({"c": char}).c == ""
    span = TextSpan({"text": "abc" + char + "xyz", "font": "Arial" + char})
    assert span.text == "abcxyz"
    assert span.font == "Arial"
    span.text = char + "valid"
    assert span.text == "valid"


def test_valid_xml_characters_are_unchanged():
    valid = "a\tb\nc\r<&> 汉字 العربية \u200b \ue000 \U0001f680"
    assert TextSpan({"text": valid}).text == valid
    assert "".join(Char({"c": c}).c for c in valid) == valid


def invalid_actual_text():
    # PDF ActualText can contain code points forbidden by XML (upstream #324).
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((40, 40), "First")
        page = pdf.new_page()
        page.insert_text((40, 40), "placeholder")
        font = page.get_fonts()[0][4]
        content = (
            f"BT /{font} 11 Tf 40 700 Td (Before) Tj "
            "/Span <</ActualText <FEFFFFFF>>> BDC (X) Tj EMC (After) Tj ET"
        )
        pdf.update_stream(page.get_contents()[0], content.encode())
        pdf.new_page().insert_text((40, 40), "Last")
        return pdf.tobytes()


@pytest.mark.parametrize("mode", ["default", "strict", "batches", "workers"])
def test_invalid_actual_text_keeps_all_pages(mode, tmp_path):
    source = tmp_path / "input.pdf"
    source.write_bytes(invalid_actual_text())
    output = tmp_path / "output.docx" if mode == "batches" else BytesIO()
    with Converter(source) as converter:
        if mode == "batches":
            converter.convert_batched(output, batch_size=1)
        else:
            converter.convert(
                output,
                raw_exceptions=mode != "default",
                multi_processing=mode == "workers",
                cpu_count=2,
            )
    doc = Document(output)
    assert len(doc.sections) == 3
    assert [p.text for p in doc.paragraphs if p.text] == [
        "First",
        "BeforeAfter",
        "Last",
    ]


@pytest.mark.parametrize("name", ["メイリオ", "示例字体", "Arial"])
def test_unicode_font_name(name):
    assert TextSpan({"font": name}).font == name
    assert TextSpan({"font": name.encode("utf-8").decode("latin-1")}).font == name
