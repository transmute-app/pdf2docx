"""PDF generators can leave a fraction of a degree in an otherwise upright baseline."""

from io import BytesIO

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.page.RawPageFitz import RawPageFitz


def tilted(page, origin, label, angle):
    page.insert_text(origin, label, morph=(fitz.Point(origin), fitz.Matrix(angle)))


@pytest.mark.parametrize("drift", [-0.042, 0.1])
@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_slightly_tilted_text_survives_page_rotation_and_restore(rotation, drift):
    with fitz.open() as pdf:
        page = pdf.new_page(width=300, height=300)
        tilted(page, (150, 150), "Diagram", rotation + drift)
        page.set_rotation(rotation)
        source = pdf.tobytes()
    out = BytesIO()
    with Converter(stream=source) as converter:
        converter.parse()
        layout = converter.store()
        converter.restore(layout)
        converter.make_docx(out)
    assert Document(out).element.body.xpath(".//w:t/text()") == ["Diagram"]


def test_repeated_headers_use_same_direction_as_body():
    with fitz.open() as pdf:
        for page_number in range(3):
            page = pdf.new_page()
            tilted(page, (60, 45), "Quarterly report", -0.042)
            page.insert_text((60, 130), f"Body {page_number + 1}")
        source = pdf.tobytes()
    out = BytesIO()
    with Converter(stream=source) as converter:
        converter.convert(out, headers_footers="word")
    doc = Document(out)
    assert doc.sections[0].header.paragraphs[0].text.strip() == "Quarterly report"
    assert "Quarterly report" not in doc.element.body.xpath(".//w:t/text()")


@pytest.mark.parametrize("angle", [0.5, 24, 45, 89.5, 135])
def test_diagonal_text_retains_its_source_direction(angle):
    with fitz.open() as pdf:
        page = pdf.new_page()
        tilted(page, (160, 170), "Diagonal", angle)
        original = page.get_text("dict")["blocks"][0]["lines"][0]["dir"]
        result = RawPageFitz(page)._preprocess_text(ocr=0)
    assert result[0]["lines"][0]["dir"] == original
