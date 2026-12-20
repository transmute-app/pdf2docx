"""Narrow pictures and their editable labels are not duplicate text."""

from io import BytesIO

from docx import Document
from docx.oxml.ns import qn
import pymupdf as fitz
import pytest

from pdf2docx import Converter


def overlay(text, font_size, image_box, *, duplicate=False):
    with fitz.open() as pdf:
        page = pdf.new_page(width=260, height=260)
        for _ in range(2 if duplicate else 1):
            page.insert_text((32, 60), text, fontsize=font_size)
        pix = fitz.Pixmap(fitz.csRGB, (0, 0, 40, 40), False)
        pix.clear_with(170)
        page.insert_image(image_box, stream=pix.tobytes(), overlay=False)
        return pdf.tobytes()


@pytest.mark.parametrize("batched", [False, True])
@pytest.mark.parametrize(
    "label,font_size,image_box",
    [
        ("1", 5, (26, 46, 44, 64)),
        ("Text beside a picture", 11, (78, 55, 82, 59)),
        ("Wide caption", 6, (18, 33, 90, 105)),
    ],
)
def test_both_picture_and_label_survive(tmp_path, label, font_size, image_box, batched):
    out = tmp_path / "output.docx"
    with Converter(stream=overlay(label, font_size, image_box)) as converter:
        if batched:
            converter.convert_batched(out, batch_size=1)
        else:
            converter.convert(out, raw_exceptions=True)
    doc = Document(out)
    [anchor] = doc.element.body.iter(qn("wp:anchor"))
    assert anchor.get("behindDoc") == "1"
    assert "".join(node.text for node in doc.element.body.iter(qn("w:t"))) == label


def test_duplicate_text_on_a_picture_is_still_removed():
    out = BytesIO()
    with Converter(
        stream=overlay("1", 5, (26, 46, 44, 64), duplicate=True)
    ) as converter:
        with pytest.warns(DeprecationWarning, match="float_image_ignorable_gap"):
            converter.convert(out, float_image_ignorable_gap=15)
    doc = Document(out)
    assert len(doc.element.body.xpath(".//wp:anchor")) == 1
    assert [node.text for node in doc.element.body.iter(qn("w:t"))] == ["1"]


def test_nearby_inline_picture_stays_inline():
    out = BytesIO()
    with Converter(stream=overlay("Aside", 11, (100, 51, 108, 59))) as converter:
        converter.convert(out)
    doc = Document(out)
    assert len(doc.inline_shapes) == 1
    assert not doc.element.body.xpath(".//wp:anchor")
