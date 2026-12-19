"""Check the media parts Word will actually open, including batched output."""

from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from docx import Document
from docx.oxml.ns import qn
from PIL import Image
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.image.ImagesExtractor import ImagesExtractor


def images(output):
    with ZipFile(output) as archive:
        return [
            archive.read(name)
            for name in archive.namelist()
            if name.startswith("word/media/")
        ]


@pytest.mark.parametrize("mode", ["direct", "batch", "workers", "restored"])
def test_rotated_scan_keeps_native_jpeg_and_center(mode, tmp_path):
    source = Path(__file__).parent / "samples" / "demo-image-rotation.pdf"
    output = tmp_path / "report.docx"
    with Converter(source) as converter:
        page = converter.fitz_doc[0]
        original = page.parent.extract_image(page.get_images()[0][0])["image"]
        width, height = page.rect.width, page.rect.height
        if mode == "batch":
            converter.convert_batched(output)
        elif mode == "restored":
            converter.parse(**converter.default_settings)
            with Converter(source) as restored:
                restored.restore(converter.store())
                restored.make_docx(output, **restored.default_settings)
        else:
            converter.convert(
                output,
                multi_processing=mode == "workers",
                cpu_count=1,
                raw_exceptions=True,
            )
    assert images(output) == [original]
    body = Document(output).element.body
    (anchor,) = body.iter(qn("wp:anchor"))
    (transform,) = anchor.iter(qn("a:xfrm"))
    assert transform.get("rot") == str(90 * 60000)
    extent = anchor.find(qn("wp:extent"))
    offsets = [int(node.text) for node in anchor.iter(qn("wp:posOffset"))]
    for size, offset, key in zip((width, height), offsets, ("cx", "cy")):
        assert (2 * offset + int(extent.get(key))) / 12700 == pytest.approx(
            size, abs=0.1
        )


@pytest.mark.parametrize("batched", [False, True])
def test_adobe_jpeg_becomes_word_compatible_rgb(batched, tmp_path):
    original = BytesIO()
    Image.new("RGB", (20, 20), (220, 50, 30)).save(original, format="JPEG")
    # APP14 Adobe header in place of JFIF. A valid PDF image that python-docx
    # does not accept directly, as in the demo-issue-340 fixture.
    adobe = (
        b"\xff\xd8\xff\xee\x00\x0eAdobe\x00d\x80\x00\x00\x00\x01"
        + original.getvalue()[20:]
    )
    with fitz.open() as pdf:
        page = pdf.new_page()
        xref = page.insert_image((10, 10, 90, 90), stream=adobe)
        assert pdf.extract_image(xref)["image"][6:11] == b"Adobe"
        source = pdf.tobytes()
    output = tmp_path / "image.docx"
    with Converter(stream=source) as converter:
        (converter.convert_batched if batched else converter.convert)(output)
    (data,) = images(output)
    with Image.open(BytesIO(data)) as converted:
        assert converted.format == "PNG"
        assert converted.mode == "RGB"
        assert converted.getpixel((10, 10)) == pytest.approx((220, 50, 30), abs=3)


@pytest.mark.parametrize("batched", [False, True])
def test_public_compression_options(batched, tmp_path):
    output = tmp_path / "compressed.docx"
    with fitz.open() as pdf:
        page = pdf.new_page()
        photo = fitz.Pixmap(fitz.csRGB, (0, 0, 480, 320), False)
        photo.clear_with(119)
        page.insert_image((20, 20, 140, 100), stream=photo.tobytes())
        source = pdf.tobytes()
    with Converter(stream=source) as converter:
        convert = converter.convert_batched if batched else converter.convert
        convert(output, image_max_dpi=72, image_format="jpeg", image_jpeg_quality=80)
    (picture,) = images(output)
    with Image.open(BytesIO(picture)) as im:
        assert im.size == (120, 80)
        assert im.format == "JPEG"


def test_isolated_alpha_samples_become_png():
    rgb = fitz.Pixmap(fitz.csRGB, (0, 0, 20, 20), True)
    rgb.clear_with(123)
    mask = fitz.Pixmap(None, rgb)
    assert mask.colorspace is None
    raw = ImagesExtractor._to_raw_dict(mask, mask.irect)
    with Image.open(BytesIO(raw["image"])) as im:
        assert im.mode == "L"
        assert im.tobytes() == mask.samples


@pytest.mark.parametrize(
    "name, value",
    [
        ("image_format", "pdf"),
        ("image_max_dpi", -100),
        ("image_jpeg_quality", 0),
        ("image_jpeg_quality", True),
        ("image_png_compress_level", 10),
    ],
)
def test_reject_invalid_options_before_extracting_any_images(tmp_path, name, value):
    with fitz.open() as pdf:
        pdf.new_page()
        data = pdf.tobytes()
    with Converter(stream=data) as converter:
        for convert in (converter.convert, converter.convert_batched):
            with pytest.raises(ValueError, match=name):
                convert(tmp_path / "empty.docx", **{name: value})
            assert not converter.pages
    assert not list(tmp_path.iterdir())
