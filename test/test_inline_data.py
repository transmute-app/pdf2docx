"""Inline pixels can look like PDF text, graphics and even image delimiters."""

import base64
from io import BytesIO
from random import Random
import zlib

from PIL import Image
import pymupdf as fitz
import pytest

from pdf2docx.image.ContentStream import hide_paint, marked_images, painted_resources
from pdf2docx.image.ImagesExtractor import ImagesExtractor


@pytest.mark.parametrize("header, length", [
    (b"/W 16 /H 2 /CS /G /BPC 8", 32),
    (b"/Width 4 /Height 3 /ColorSpace /DeviceRGB /BitsPerComponent 8", 36),
    (b"/CS /CMYK /BPC 16 /W 2 /H 2", 32),
    (b"/IM true /W 9 /H 16 /Decode [1 0]", 32),
    (b"/W 7 /H 8 /BPC 4 /CS /DeviceGray", 32),
    (b"/W 16 /H 2 % BT\n /CS /G /BP#43 8", 32),
])
@pytest.mark.parametrize("separator", [b" ", b"\n", b"\r\n"])
def test_binary_pixels_never_become_operators(header, length, separator):
    pixels = b" EI BT Tr /Photo Do ".ljust(length, b"\0")
    image = b"BI " + header + b" ID" + separator + pixels + b"\nEI"
    content = image + b" /Figure << /MCID 2 >> BDC /Map Do EMC BT ET"
    assert painted_resources(content) == [b"Map"]
    assert list(marked_images(content)) == [(b"Map", 2)]
    assert hide_paint(content, True, {b"Photo"}) == content[:-3] + b" 3 Tr  ET"
    assert hide_paint(content, False, set(), hide_inline=True) == b" " + content[len(image):]


@pytest.mark.parametrize("name", [b"/F /A85", b"/Filter /ASCII85Decode"])
def test_ascii85_end_can_follow_whitespace_and_ei(name):
    # ASCII85 accepts arbitrary whitespace, even around a pair of EI digits.
    data = b"!! EI ! BT Tm !~>"
    assert len(base64.a85decode(data, adobe=True)) == 8
    image = b"BI /W 8 /H 1 /BPC 8 /CS /G " + name + b" ID " + data + b"\rEI"
    source = image + b" q BT ET Q"
    assert hide_paint(source, True, set()) == image + b" q BT 3 Tr  ET Q"


@pytest.mark.parametrize("header", [
    b"/W 20 /H 5 /CS /G /BPC 8", b"/F /ASCIIHexDecode", b"/F /A85",
])
def test_incomplete_inline_data_keeps_original_bytes(header):
    content = b"BI " + header + b" ID fake EI /Photo Do BT ET"
    assert hide_paint(content, True, {b"Photo"}, hide_inline=True) == content


def test_binary_image_appears_once_and_is_unchanged_by_text_filter():
    pixels = b"abc EI BT /Logo Do Tm xyz".ljust(30, b"!")
    with fitz.open() as doc:
        page = doc.new_page(width=160, height=110)
        stream = doc.get_new_xref()
        doc.update_object(stream, "<<>>")
        doc.update_stream(stream, b"q 120 0 0 40 10 40 cm BI /W 30 /H 1 /CS /G /BPC 8 ID "
                          + pixels + b" EI Q")
        page.set_contents(stream)
        page.insert_text((10, 100), "Caption")
        content = page.read_contents()
        reference = page.get_pixmap(clip=(10, 30, 130, 70)).samples
        extractor = ImagesExtractor(page)
        with extractor.reuse_clips():
            box = fitz.Rect(10, 30, 130, 70)
            assert extractor.clip_page_to_pixmap(box, zoom=1).samples == reference
            assert not extractor.detect_svg_contours(2, 2, 2, 2)
        assert page.read_contents() == content
        assert "Caption" in page.get_text()
        assert len(extractor.extract_images()) == 1


@pytest.mark.parametrize("encoding", [b"/F /Fl", b"/Filter [/FlateDecode]"])
@pytest.mark.parametrize("level", [0, 6])
def test_compressed_bytes_are_skipped_in_bounded_chunks(encoding, level):
    pixels = b" EI BT /Fake Do " + b"q" * 250000 + Random(17).randbytes(50000)
    compressed = zlib.compress(pixels, level)
    if level == 0:
        assert b" EI BT" in compressed
    image = (b"BI /CS /G /H 1 /BPC 8 /W " + str(len(pixels)).encode()
             + b" " + encoding + b" ID\r\n" + compressed + b"\nEI")
    source = image + b" /Map Do BT ET"
    assert hide_paint(source, True, {b"Fake"}) == image + b" /Map Do BT 3 Tr  ET"
    assert hide_paint(source, False, set(), hide_inline=True) == b"  /Map Do BT ET"
    assert painted_resources(source) == [b"Map"]


@pytest.mark.parametrize("encoding", [b"/F /DCT", b"/Filter /DCTDecode"])
def test_skip_jpeg_comments_containing_operators(encoding):
    data = BytesIO()
    Image.new("RGB", (8, 8), "red").save(data, "JPEG", comment=b" EI BT /Logo Do ")
    assert b" EI BT" in data.getvalue()
    image = b"BI /W 8 /H 8 /CS /RGB /BPC 8 " + encoding + b" ID " + data.getvalue() + b" EI"
    assert hide_paint(image + b" BT ET", True, {b"Logo"}) == image + b" BT 3 Tr  ET"


@pytest.mark.parametrize("data", [b"", b" fake EI BT", b" " + zlib.compress(b"abc")[:-2]])
def test_invalid_flate_payload_aborts_rewriting(data):
    image = b"BI /W 3 /H 1 /F /Fl ID" + data
    assert hide_paint(image, True, set(), hide_inline=True) == image
