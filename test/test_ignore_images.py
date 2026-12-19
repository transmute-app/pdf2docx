"""Omit embedded, floating and vector pictures without rasterizing them."""

from io import BytesIO
from zipfile import ZipFile

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.image.ImagesExtractor import ImagesExtractor


def report():
    with fitz.open() as pdf:
        page = pdf.new_page()
        pixmap = fitz.Pixmap(fitz.csRGB, (0, 0, 90, 60), False)
        pixmap.clear_with(40)
        image = pixmap.tobytes("png")
        page.insert_image((50, 50, 140, 110), stream=image)
        page.draw_circle((250, 100), 30, color=(0, 0, 1), fill=(1, 0, 0))
        page.insert_text((50, 160), "Picture caption")
        for x in (50, 175, 300):
            page.draw_line((x, 200), (x, 280))
        for y in (200, 240, 280):
            page.draw_line((50, y), (300, y))
        for i, word in enumerate(("Item", "Total", "Books", "25")):
            page.insert_text((60 + (i % 2) * 125, 223 + (i // 2) * 40), word)
        page = pdf.new_page()
        page.insert_image((40, 60, 490, 360), stream=image)
        return pdf.tobytes()


@pytest.mark.parametrize("mode", ["regular", "batched", "workers", "restored"])
def test_no_media_preserves_caption_table_and_blank_page(tmp_path, mode):
    data = report()
    output = tmp_path / "text.docx"
    with Converter(stream=data) as pdf:
        if mode == "batched":
            pdf.convert_batched(output, batch_size=1, ignore_images=True)
        elif mode == "restored":
            pdf.parse(ignore_images=True)
            with Converter(stream=data) as other:
                other.restore(pdf.store())
                other.make_docx(output)
        else:
            pdf.convert(output, ignore_images=True, multi_processing=mode == "workers")
    with ZipFile(output) as archive:
        assert not any(path.startswith("word/media/") for path in archive.namelist())
    document = Document(output)
    assert len(document.sections) == 2
    assert [p.text for p in document.paragraphs if p.text] == ["Picture caption"]
    table, = document.tables
    assert [c.text for row in table.rows for c in row.cells] == ["Item", "Total", "Books", "25"]


def test_skips_image_and_vector_extraction(monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail("tried to decode or rasterize a picture")

    monkeypatch.setattr(ImagesExtractor, "__init__", fail)
    with Converter(stream=report()) as pdf:
        assert pdf.extract_tables(ignore_images=True) == [[["Item", "Total"], ["Books", "25"]]]


def test_setting_is_per_conversion_and_boolean():
    with Converter(stream=report()) as pdf:
        with pytest.raises(TypeError, match="ignore_images"):
            pdf.parse(ignore_images="yes")
        pdf.convert(BytesIO(), ignore_images=True)
        output = BytesIO()
        pdf.convert(output)
    with ZipFile(output) as archive:
        assert any(path.startswith("word/media/") for path in archive.namelist())
