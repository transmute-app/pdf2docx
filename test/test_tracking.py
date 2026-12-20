"""Reproduce dense PDF paragraphs in Word without changing glyph sizes."""

from io import BytesIO

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.page.RawPageFitz import RawPageFitz, _condensed_spacing


def sample(spacing, rotation=0):
    with fitz.open() as pdf:
        page = pdf.new_page(width=360, height=250)
        page.insert_text((45, 65), "Compact example paragraph", fontsize=12)
        ref, = page.get_contents()
        data = pdf.xref_stream(ref)
        pdf.update_stream(ref, data.replace(b"BT", f"BT {spacing} Tc".encode()))
        page.set_rotation(rotation)
        return pdf.tobytes()


@pytest.mark.parametrize("mode", ["direct", "layout", "batched", "worker"])
def test_negative_character_spacing_is_editable(tmp_path, mode):
    source = tmp_path / "dense.pdf"
    source.write_bytes(sample(-0.2))
    out = tmp_path / "out.docx"
    with Converter(source) as converter:
        if mode == "layout":
            converter.parse()
            with Converter(source) as restored:
                restored.restore(converter.store())
                restored.make_docx(out)
        elif mode == "batched":
            converter.convert_batched(out)
        else:
            converter.convert(out, multi_processing=mode == "worker", cpu_count=1)
    document = Document(out)
    assert [p.text for p in document.paragraphs if p.text] == ["Compact example paragraph"]
    assert document.element.body.xpath(".//w:rPr/w:spacing/@w:val") == ["-4"]
    assert document.element.body.xpath(".//w:rPr/w:sz/@w:val") == ["24"]
    assert not document.element.body.xpath(".//w:rPr/w:w")


@pytest.mark.parametrize("spacing", [0, 0.2, -0.01, -0.9])
def test_skip_ordinary_expanded_and_extreme_tracking(spacing):
    with fitz.open(stream=sample(spacing)) as pdf:
        span, = RawPageFitz(pdf[0])._preprocess_text(ocr=0)[0]["lines"][0]["spans"]
        assert "char_spacing" not in span


def test_manual_scale_overrides_measured_tracking():
    target = BytesIO()
    with Converter(stream=sample(-0.2)) as converter:
        converter.convert(target, text_scale=0.98)
    body = Document(target).element.body
    assert body.xpath(".//w:rPr/w:w/@w:val") == ["98"]
    assert not body.xpath(".//w:rPr/w:spacing")


def test_skip_rotated_pages_and_vertical_labels():
    with fitz.open(stream=sample(-0.2, 90)) as pdf:
        assert "char_spacing" not in RawPageFitz(pdf[0])._preprocess_text(ocr=0)[0]["lines"][0]["spans"][0]
    with fitz.open() as pdf:
        page = pdf.new_page()
        page.insert_text((40, 270), "Vertical example label", fontsize=12, rotate=90)
        ref, = page.get_contents()
        pdf.update_stream(ref, pdf.xref_stream(ref).replace(b"BT", b"BT -0.2 Tc"))
        span, = RawPageFitz(page)._preprocess_text(ocr=0)[0]["lines"][0]["spans"]
        assert "char_spacing" not in span


def measured(gaps, text="a", width=5):
    chars = []
    x = 0
    for gap in [0, *gaps]:
        x += gap
        chars.append({"c": text, "bbox": (x, 0, x + width, 12)})
        x += width
    return _condensed_spacing({"font": "Example", "size": 10, "chars": chars})


def test_nonuniform_advances_allow_mild_condensing_only():
    assert measured([-0.1, 0, -0.2] * 4) == -0.1
    assert measured([-0.11, -0.02, -0.2] * 4) == -0.15
    assert measured([-0.9] + [0] * 10) == 0  # a single kerned pair
    assert measured([-0.1] * 12 + [-2]) == 0  # overlap or duplicate glyph
    assert measured([-0.15] * 12, text="\u200b") == 0
    assert measured([-0.15] * 12, width=0) == 0
    assert measured([-0.15] * 3) == 0
