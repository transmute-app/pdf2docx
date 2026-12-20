"""Regression tests for PDF resource names that happen to contain operators."""

import pymupdf as fitz
import pytest

from pdf2docx.image.ContentStream import has_inline_image, hide_paint
from pdf2docx.image.ImagesExtractor import ImagesExtractor


@pytest.mark.parametrize("name", ["imgBTPhoto", "imgTd0", "Tm", "BT", "Pic2Tr"])
def test_clipping_a_randomly_named_photo_does_not_erase_it(name):
    with fitz.open() as pdf:
        page = pdf.new_page(width=160, height=160)
        picture = fitz.Pixmap(fitz.csRGB, (0, 0, 40, 40), False)
        picture.clear_with(60)
        image = page.insert_image((10, 10, 50, 50), stream=picture.tobytes())
        pdf.xref_set_key(
            page.xref, "Resources", f"<< /XObject << /{name} {image} 0 R >> >>"
        )
        content = f"q 40 0 0 40 10 110 cm /{name}\nDo Q".encode()
        pdf.update_stream(page.get_contents()[0], content)
        page.insert_text((10, 85), "Text")
        renderer = ImagesExtractor(page)
        for hide in (False, True, False):
            pix = renderer.clip_page_to_pixmap(zoom=1, rm_image=hide)
            assert pix.pixel(20, 20) == ((255,) * 3 if hide else (60,) * 3)
            assert page.read_contents().startswith(content)
        assert "Text" in page.get_text()


@pytest.mark.parametrize("stream", [
    b"/BT /Tr /Tm /Td /Photo /Do",
    b"1 0 0 1 0 0 cm /logoTm Do % BT 2 Tr /Photo Do\nQ",
    rb"(BT (\( Td \)) /Photo Do ) Tj",
    b"BI /W 7 /H 1 /CS /G /BPC 8 ID BT Tm\x00x EI Q",
    b"BI /W 7 /H 1 /CS /G /BPC 8 ID BT Tm\x00x",
    b"(unclosed BT /Photo Do",
    b"q <4254> Tj <BT /Photo Do",
    b"q /Photo /Other Do Q",
])
def test_non_operators_untouched(stream):
    assert hide_paint(stream, True, {b"Photo"}) == stream


@pytest.mark.parametrize("space", [b" ", b"\t", b"\r\n", b"\0", b"% comment\n"])
def test_suppress_only_the_requested_image(space):
    stream = b"q /Ph#6fto" + space + b"Do /Else Do Q"
    assert hide_paint(stream, False, {b"Photo"}).split() == [b"q", b"/Else", b"Do", b"Q"]


def test_inline_data_and_subsequent_text_in_one_stream():
    image = b"BI /W 2 /H 1 /CS /RGB /BPC 8 ID BT Tr! EI"
    text = b"BT /Font 8 Tf 1 Tr 0 0 Td (TEST) Tj ET"
    hidden = hide_paint(image + b" " + text, True, set())
    assert hidden.startswith(image)
    assert hidden.count(b"3 Tr") == 3
    assert hide_paint(text, False, set()) == text
    assert hide_paint(b"q 1 0 0 rg Q", True, set()) == b"q 1 0 0 rg Q"


@pytest.mark.parametrize("name", ["BI", "fzImg-PBI-k9", "logo-BITMAP"])
def test_image_name_does_not_disable_direct_placement(name, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("the image name is not a BI operator")

    with fitz.open() as pdf:
        page = pdf.new_page(width=200, height=180)
        picture = fitz.Pixmap(fitz.csRGB, (0, 0, 60, 40), False)
        picture.clear_with(87)
        image = page.insert_image((20, 20, 80, 60), pixmap=picture)
        pdf.xref_set_key(page.xref, "Resources", f"<< /XObject << /{name} {image} 0 R >> >>")
        content = f"q 60 0 0 40 20 120 cm /{name} Do Q".encode()
        pdf.update_stream(page.get_contents()[0], content)
        monkeypatch.setattr(fitz.Page, "get_image_rects", unexpected)
        raw, = ImagesExtractor(page).extract_images()
        assert tuple(raw["bbox"]) == (20, 20, 80, 60)
        assert (raw["width"], raw["height"]) == (60, 40)


@pytest.mark.parametrize("content, expected", [
    (b"q BI /W 1 /H 1 /BPC 8 /CS /G ID x EI Q", True),
    (b"BI/W 1/H 1", True),
    (b"% comment\nBI\t/CS /RGB", True),
    (b"/BI Do", False),
    (b"/fzImg-BIabc Do", False),
    (b"BT (BI) Tj ET", False),
    (rb"BT (escaped \(BI\)) Tj ET", False),
    (b"q % BI /W 1\n Q", False),
    (b"q /F0 12 Tf Q", False),
    (b"/Bitmap Do BI /W 1", True),
])
def test_only_inline_image_operators_require_an_image_lookup(content, expected):
    assert has_inline_image(content) is expected


@pytest.mark.parametrize("separator", [b" ", b"\n", b"\x00", b"% text BT /Pic Do\n"])
def test_skip_coordinates_without_skipping_operands(separator):
    """Only operator tokens change, including when comments divide operands."""
    from pdf2docx.image.ContentStream import painted_resources

    drawing = (b"1.25 0 -18.3 4.5 342 81 c 3.9 11 l h S\n" * 400
               + b"badBT q2Tr abcBI xTm abcTd /Pic" + separator + b"1 Do "
               + b"(BT /Pic Do) Tj << /Key <425420446f> >>")
    assert not has_inline_image(drawing)
    assert painted_resources(drawing) is None
    assert hide_paint(drawing, True, {b"Pic"}) == drawing
    suffix = b"/P#69c" + separator + b"Do[0]BT 1 Tr ET"
    assert painted_resources(suffix) == [b"Pic"]
    assert hide_paint(drawing + suffix, True, {b"Pic"}) == drawing + b" [0]BT 3 Tr  1 Tr 3 Tr  ET"


def test_drawing_scanner_skips_numeric_runs_but_readers_keep_marked_content():
    from pdf2docx.image.ContentStream import _tokens, marked_images, painted_resources

    drawing = b"0.5 0.8 0.2 rg 50 61 m 80 90 l S\n" * 1000
    stream = drawing + b"/Figure << /MCID 10 >> BDC /Map Do EMC"
    assert len(list(_tokens(stream, paint_only=True))) < 15
    assert list(marked_images(stream)) == [(b"Map", 10)]
    assert painted_resources(stream) == [b"Map"]


def test_operator_suffixes_inside_names_and_strings_stay_opaque():
    from pdf2docx.image.ContentStream import painted_resources

    content = (b"(BT (More) /Fake Do) Tj <4249> Tj /BTTest BI "
               b"/W 3 /H 1 /CS /G ID /Fake Do BT EI 1 0 0 1 20 40 Tm /Logo Do")
    assert has_inline_image(content)
    assert painted_resources(content) == [b"Logo"]
    assert hide_paint(content, True, {b"Logo", b"Fake"}) == content.replace(b"Tm /Logo Do", b"Tm 3 Tr   ")


@pytest.mark.parametrize("paint_only", [False, True])
def test_all_single_bytes_advance_or_terminate_the_scanner(paint_only):
    from pdf2docx.image.ContentStream import _tokens

    for i in range(256):
        stream = bytes([i])
        for start, end, token in _tokens(stream, paint_only=paint_only):
            assert (start, end, token) == (0, 1, stream)
