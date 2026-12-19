"""Serialized coordinates belong to the displayed page, even after a rotated PDF."""

from io import BytesIO

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import ConversionException, Converter
from pdf2docx.common.Element import Element
from pdf2docx.layout.Blocks import Blocks
from pdf2docx.text.Line import Line


def rotated_pdf(rotation):
    with fitz.open() as pdf:
        page = pdf.new_page(width=160, height=200)
        picture = fitz.Pixmap(fitz.csRGB, (0, 0, 60, 20), False)
        picture.clear_with(40)
        page.insert_image((10, 15, 70, 35), stream=picture.tobytes())
        page.set_rotation(rotation)
        return pdf.tobytes()


def first_block(converter):
    pages = converter.store()["pages"]
    return pages[0]["sections"][0]["columns"][0]["blocks"][0]


@pytest.mark.parametrize("rotation", [90, 180, 270])
def test_roundtrip_preserves_displayed_geometry(rotation, tmp_path):
    source = rotated_pdf(rotation)
    layout = tmp_path / "layout.json"
    with Converter(stream=source) as converter:
        converter.parse(**converter.default_settings)
        matrix = converter.fitz_doc[0].rotation_matrix
        expected = fitz.Rect(10, 15, 70, 35) * matrix
        assert first_block(converter)["bbox"] == tuple(expected)
        converter.serialize(layout)
    with Converter(stream=source) as restored:
        restored.deserialize(layout)
        block = first_block(restored)
        assert tuple(block["bbox"]) == tuple(expected)
        assert tuple(block["lines"][0]["spans"][0]["bbox"]) == tuple(expected)
        out = BytesIO()
        restored.make_docx(out, **restored.default_settings)
        assert Document(out).sections[0].page_width.pt == (
            160 if rotation == 180 else 200
        )


@pytest.mark.parametrize("raw, error", [(False, ConversionException), (True, ValueError)])
def test_failed_restoration_resets_rotation(monkeypatch, raw, error):
    def stop(*args):
        assert Line({"dir": (1, 0)}).dir == [0, 1]
        raise ValueError("layout error")

    monkeypatch.setattr(Blocks, "restore", stop)
    with (
        Converter(stream=rotated_pdf(90)) as converter,
        pytest.raises(error, match="layout error") as failure,
    ):
        converter.parse(raw_exceptions=raw)
    if not raw:
        assert "page 1" in str(failure.value)
        assert isinstance(failure.value.__cause__, ValueError)
    assert Line({"dir": (1, 0)}).dir == [1, 0]


def test_nested_rotation_scope():
    with Element.page_rotation(fitz.Matrix(90)):
        with Element.page_rotation(fitz.Matrix(180)):
            assert Line({"dir": (1, 0)}).dir == [-1, 0]
        assert Line({"dir": (1, 0)}).dir == [0, 1]
    assert Line({"dir": (1, 0)}).dir == [1, 0]
