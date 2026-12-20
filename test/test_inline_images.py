"""Bitmap placements outside the page's XObject dictionary."""

from io import BytesIO
from zipfile import ZipFile

from docx import Document
from PIL import Image
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.image.ImagesExtractor import ImagesExtractor


def inline_pdf(matrix="40 0 0 50 35 190", ordinary=False, overlap=False):
    with fitz.open() as pdf:
        page = pdf.new_page(width=300, height=400)
        stream = pdf.get_new_xref()
        pdf.update_object(stream, "<<>>")
        pdf.update_stream(
            stream,
            f"q {matrix} cm BI /W 8 /H 8 /CS /RGB /BPC 8 /F /ASCIIHexDecode ID ".encode()
            + b"FF3300" * 64
            + b"> EI Q",
        )
        page.set_contents(stream)
        if ordinary:
            image = fitz.Pixmap(fitz.csRGB, (0, 0, 12, 12), False)
            image.clear_with(60)
            left = 60 if overlap else 170
            page.insert_image((left, 160, left + 40, 200), stream=image.tobytes())
        return pdf.tobytes()


def widget_pdf():
    with fitz.open() as pdf:
        page = pdf.new_page(width=300, height=400)
        picture = Image.new("RGBA", (80, 80), (31, 52, 72, 255))
        picture.paste((0, 0, 0, 0), (40, 0, 80, 80))
        buf = BytesIO()
        picture.save(buf, format="PNG")
        image_ref = page.insert_image((0, 0, 80, 80), stream=buf.getvalue())
        # Move a regular image into a form widget's appearance stream.
        pdf.xref_set_key(page.xref, "Resources", "<<>>")
        pdf.xref_set_key(page.xref, "Contents", "null")
        widget = fitz.Widget()
        widget.field_name = "Illustration"
        widget.field_type = fitz.PDF_WIDGET_TYPE_TEXT
        widget.rect = fitz.Rect(110, 70, 190, 150)
        ref = page.add_widget(widget).xref
        stream = pdf.get_new_xref()
        pdf.update_object(
            stream,
            f"<< /Type /XObject /Subtype /Form /BBox [0 0 80 80] /Resources << /XObject << /Pic {image_ref} 0 R >> >> >>",
        )
        pdf.update_stream(stream, b"q 80 0 0 80 0 0 cm /Pic Do Q")
        pdf.xref_set_key(ref, "AP", f"<< /N {stream} 0 R >>")
        return pdf.tobytes()


@pytest.mark.parametrize("batched", [False, True])
@pytest.mark.parametrize("source", [inline_pdf, widget_pdf])
def test_non_resource_images_reach_word(tmp_path, source, batched):
    target = tmp_path / "converted.docx"
    with Converter(stream=source()) as converter:
        assert not converter.fitz_doc[0].get_images()
        if batched:
            converter.convert_batched(target)
        else:
            converter.convert(target, raw_exceptions=True)
    assert len(Document(target).element.body.xpath(".//w:drawing")) == 1
    with ZipFile(target) as archive:
        [media] = [n for n in archive.namelist() if n.startswith("word/media/")]
        with Image.open(BytesIO(archive.read(media))) as img:
            if source is widget_pdf:
                assert img.size == (80, 80)
                assert img.getpixel((2, 2)) == (31, 52, 72, 255)
                assert img.getpixel((70, 2))[3] == 0
            else:
                assert img.size == (8, 8)
                assert img.getpixel((2, 2)) == (255, 51, 0)


@pytest.mark.parametrize(
    "matrix,expected",
    [
        ("40 0 0 50 35 190", (0, False)),
        ("0 40 -50 0 85 190", (270, False)),
        ("40 0 0 -50 35 240", (0, True)),
    ],
)
def test_inline_orientation(matrix, expected):
    with fitz.open(stream=inline_pdf(matrix)) as pdf:
        [raw] = ImagesExtractor(pdf[0]).extract_images()
        assert (raw["rotation"], raw.get("flip_v", False)) == expected
        assert raw["bbox"][0] == 35


def test_mixed_images_are_distinct():
    with fitz.open(stream=inline_pdf(ordinary=True)) as pdf:
        images = ImagesExtractor(pdf[0]).extract_images()
        assert sorted(img["width"] for img in images) == [8, 12]


def test_overlapping_blocks_composited_once():
    with fitz.open(stream=inline_pdf(ordinary=True, overlap=True)) as pdf:
        [image] = ImagesExtractor(pdf[0]).extract_images()
        assert image["bbox"] == pytest.approx((35, 160, 100, 210), abs=0.001)
        with Image.open(BytesIO(image["image"])) as pixels:
            assert pixels.getpixel((2, 2)) == (255, 51, 0)
            assert pixels.getpixel((pixels.width - 2, 2)) == (60, 60, 60)


@pytest.mark.parametrize("matrix", ["1 0 0 1 30 90", "40 0 0 50 350 190"])
def test_ignore_tiny_or_outside_placements(matrix):
    with fitz.open(stream=inline_pdf(matrix)) as pdf:
        assert not ImagesExtractor(pdf[0]).extract_images()


def test_inline_image_in_a_form():
    with fitz.open(stream=inline_pdf()) as source, fitz.open() as pdf:
        page = pdf.new_page(width=300, height=400)
        page.show_pdf_page(page.rect, source, 0)
        [image] = ImagesExtractor(page).extract_images()
        assert image["bbox"] == (35, 160, 75, 210)


def test_skip_duplicate_extraction_on_text_and_ordinary_pages(monkeypatch):
    with fitz.open() as pdf:
        page = pdf.new_page(width=300, height=400)
        page.insert_text((35, 90), "BI in text is not a picture")

        def forbidden(*args, **kwargs):
            raise AssertionError("Unexpected image materialization")

        monkeypatch.setattr(fitz.Page, "get_text", forbidden)
        assert not ImagesExtractor(page).extract_images()
        image = fitz.Pixmap(fitz.csRGB, (0, 0, 10, 10), False)
        image.clear_with(120)
        page.insert_image((30, 110, 60, 140), stream=image.tobytes())
        assert len(ImagesExtractor(page).extract_images()) == 1


@pytest.mark.parametrize("form", [False, True])
def test_exclude_inline_and_named_images_from_vector_clips(form):
    with fitz.open(stream=inline_pdf(ordinary=True)) as source, fitz.open() as pdf:
        if form:
            page = pdf.new_page(width=300, height=400)
            page.show_pdf_page(page.rect, source, 0)
        else:
            page = source[0]
        page.draw_rect((240, 180, 265, 200), fill=(0, 0, 0))
        original = page.get_pixmap().samples
        renderer = ImagesExtractor(page)
        with renderer.reuse_clips():
            hidden = renderer.clip_page_to_pixmap(zoom=1, rm_image=True)
            assert hidden.pixel(46, 170) == hidden.pixel(183, 170) == (255, 255, 255)
            assert hidden.pixel(245, 190) == (0, 0, 0)
            assert renderer.clip_page_to_pixmap(zoom=1).samples == original
        assert page.get_pixmap().samples == original
