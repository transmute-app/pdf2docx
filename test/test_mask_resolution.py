"""PDF image masks can contain much more detail than the color plane."""

from io import BytesIO
from zipfile import ZipFile

from PIL import Image
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.image.ImagesExtractor import ImagesExtractor


def picture(colors=(2, 2), opacity=(360, 180), *, repeated=False, rotate=0, inverted=False):
    """Paint a red square through a high-resolution comb mask."""
    with fitz.open() as doc:
        page = doc.new_page(width=300, height=310)
        w, h = colors
        image = fitz.Pixmap(fitz.csRGB, w, h, bytes([255, 0, 0]) * (w * h), False)
        rect = (30, 30, 210, 120)
        ref = page.insert_image(rect, pixmap=image, keep_proportion=False, rotate=rotate)
        if repeated:
            page.insert_image(rect, xref=ref, keep_proportion=False)
        mw, mh = opacity
        stripe = [0 if x % 12 < 6 else 255 for x in range(mw)]
        mask = doc.get_new_xref()
        decode = "/Decode [1 0]" if inverted else ""
        doc.update_object(mask, f"<< /Type /XObject /Subtype /Image /Width {mw} /Height {mh} "
                          f"/ColorSpace /DeviceGray /BitsPerComponent 8 {decode} >>")
        doc.update_stream(mask, bytes(stripe) * mh)
        doc.xref_set_key(ref, "SMask", f"{mask} 0 R")
        return doc.tobytes()


@pytest.mark.parametrize("mode", ["ordinary", "worker", "batch", "jpeg"])
@pytest.mark.parametrize("inverted", [False, True])
def test_detailed_mask_survives_docx(mode, inverted, tmp_path):
    target = tmp_path / "result.docx"
    with Converter(stream=picture(inverted=inverted)) as cv:
        if mode == "batch":
            cv.convert_batched(target)
        else:
            cv.convert(target, multi_processing=mode == "worker",
                       image_format="jpeg" if mode == "jpeg" else "preserve")
    with ZipFile(target) as doc:
        [path] = [p for p in doc.namelist() if p.startswith("word/media/")]
        with Image.open(BytesIO(doc.read(path))) as image:
            assert image.format == "PNG" and image.mode == "RGBA"
            assert image.size == (360, 180)
            expected = bytes([0] * 6 + [255] * 6)
            if inverted:
                expected = expected[::-1]
            assert image.getchannel("A").tobytes() == expected * (30 * 180)
            assert image.getpixel((1 if inverted else 7, 0)) == (255, 0, 0, 255)


def test_larger_color_plane_is_not_downsampled_to_the_mask():
    with fitz.open(stream=picture((120, 80), (12, 8))) as pdf:
        [raw] = ImagesExtractor(pdf[0]).extract_images()
    with Image.open(BytesIO(raw["image"])) as image:
        assert image.size == (120, 80)
        assert image.getpixel((0, 30))[-1] == 0
        assert image.getpixel((119, 30)) == (255, 0, 0, 255)


def test_mixed_aspect_ratios_keep_one_native_grid():
    pix = fitz.Pixmap(fitz.csRGB, 100, 5, b"\xff" * 1500, False)
    mask = fitz.Pixmap(fitz.csGRAY, 4, 250, b"\x7f" * 1000, False)
    result = ImagesExtractor._compose_mask(pix, mask)
    assert (result.width, result.height) == (4, 250)
    assert result.pixel(2, 80)[3] == 127


def test_overlapping_images_keep_mask_detail_without_exceeding_dpi_limit():
    from pdf2docx.image.ImageSettings import ImageSettings

    with fitz.open(stream=picture(repeated=True)) as pdf:
        [full] = ImagesExtractor(pdf[0]).extract_images()
        [small] = ImagesExtractor(pdf[0], ImageSettings(image_max_dpi=72)).extract_images()
    assert (full["width"], full["height"]) == (360, 180)
    assert (small["width"], small["height"]) == (180, 90)
    with Image.open(BytesIO(full["image"])) as image:
        assert image.convert("RGB").getpixel((2, 20)) == (255, 255, 255)
        assert image.convert("RGB").getpixel((8, 20)) == (255, 0, 0)


def test_rotation_is_applied_after_mask_reconstruction():
    with fitz.open(stream=picture(rotate=90)) as pdf:
        [raw] = ImagesExtractor(pdf[0]).extract_images()
    assert raw["rotation"] in (90, 270)
    assert (raw["width"], raw["height"]) == (360, 180)


def test_inline_mask_uses_same_composition_as_resource_image():
    def png(mode, size, color):
        buf = BytesIO()
        Image.new(mode, size, color).save(buf, format="PNG")
        return buf.getvalue()

    block = {"image": png("RGBA", (2, 2), (255, 0, 0, 255)), "mask": png("L", (60, 50), 127)}
    with fitz.open() as pdf:
        raw = ImagesExtractor(pdf.new_page())._block_image(block, fitz.Rect(1, 1, 40, 40))
    with Image.open(BytesIO(raw["image"])) as image:
        assert image.size == (60, 50) and image.getpixel((0, 0))[3] == 127


def test_mask_metadata_does_not_require_pixel_decoding(monkeypatch):
    with fitz.open(stream=picture(repeated=True)) as pdf:
        page = pdf[0]
        extractor = ImagesExtractor(page)
        group = extractor._placements(page.get_images(full=True))

        def forbidden(*args, **kwargs):
            pytest.fail("computing density should not decode the mask")

        monkeypatch.setattr(fitz, "Pixmap", forbidden)
        assert extractor._bitmap_clip_ratio(group, fitz.Rect(30, 30, 210, 120), 3) == 2


def test_missing_mask_dimensions_use_decoder_for_recovery(monkeypatch):
    with fitz.open(stream=picture()) as pdf:
        page = pdf[0]
        extractor = ImagesExtractor(page)
        paint, = extractor._placements(page.get_images(full=True))
        original = pdf.xref_get_key
        monkeypatch.setattr(pdf, "xref_get_key", lambda x, k: ("null", "null") if k == "Width"
                            else original(x, k))
        assert extractor._mask_size(paint) == (360, 180)


def test_inline_mask_density_reads_the_header_only(monkeypatch):
    from types import SimpleNamespace

    out = BytesIO()
    Image.new("L", (420, 123), 120).save(out, format="PNG")
    paint = SimpleNamespace(resource=None, block={"mask": out.getvalue()})

    def forbidden(*args, **kwargs):
        pytest.fail("no pixel data needed")

    monkeypatch.setattr(Image.Image, "load", forbidden)
    monkeypatch.setattr(fitz, "Pixmap", forbidden)
    assert ImagesExtractor(None)._mask_size(paint) == (420, 123)


@pytest.mark.parametrize("opacity, expected", [(255, True), (254, False)])
def test_opaque_mask_probe_does_not_copy_sample_bytes(opacity, expected, monkeypatch):
    with fitz.open(stream=picture(colors=(24, 16), opacity=(24, 16))) as pdf:
        page = pdf[0]
        item, = page.get_images(full=True)
        pdf.update_stream(item[1], bytes([opacity]) * (24 * 16))

        def forbidden(self):
            pytest.fail("use a view of the live mask")

        monkeypatch.setattr(fitz.Pixmap, "samples", property(forbidden))
        assert ImagesExtractor(page)._soft_mask_is_opaque(item) is expected


@pytest.mark.parametrize("length", [0, 5, 7])
def test_partial_sample_view_cannot_prove_a_mask_is_opaque(monkeypatch, length):
    from types import SimpleNamespace

    mask = SimpleNamespace(n=1, width=2, height=3, samples_mv=memoryview(bytes([255]) * length))
    monkeypatch.setattr(fitz, "Pixmap", lambda *_: mask)
    page = SimpleNamespace(parent=None)
    assert not ImagesExtractor(page)._soft_mask_is_opaque((1, 2, 2, 3))
