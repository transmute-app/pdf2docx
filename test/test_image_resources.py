"""Page resources with identical colors may have different soft masks."""

from io import BytesIO

from PIL import Image
import pymupdf as fitz
import pytest

from pdf2docx.image.ImagesExtractor import ImagesExtractor


def layers(reverse=False, extra=False):
    with fitz.open() as pdf:
        page = pdf.new_page(width=320, height=200)
        resources = []
        for i, name in enumerate(["Left", "Right", "Unused"]):
            mask = pdf.get_new_xref()
            width = 220 if i else 120
            pdf.update_object(mask, f"<< /Type /XObject /Subtype /Image /Width {width} /Height 80 "
                                    "/ColorSpace /DeviceGray /BitsPerComponent 8 >>")
            stripe = bytes((255, 0) if i else (0, 255)) * (width // 2)
            pdf.update_stream(mask, stripe * 80)
            ref = pdf.get_new_xref()
            pdf.update_object(ref, f"<< /Type /XObject /Subtype /Image /SMask {mask} 0 R "
                                   "/Width 2 /Height 2 /ColorSpace /DeviceRGB /BitsPerComponent 8 >>")
            pdf.update_stream(ref, b"\x00\x00\x80" * 4)
            resources.append(f"/{name} {ref} 0 R")
        if reverse:
            resources.reverse()
        pdf.xref_set_key(page.xref, "Resources", "<< /XObject << " + " ".join(resources) + " >> >>")
        contents = pdf.get_new_xref()
        pdf.update_object(contents, "<<>>")
        stream = (b"% /Right Do\nq 60 0 0 40 20 100 cm /Le#66t Do Q\n"
                  b"q 110 0 0 40 120 100 cm /Right Do Q")
        if extra:
            stream += b"\nq 0 60 -40 0 300 100 cm /Left Do Q"
        pdf.update_stream(contents, stream)
        pdf.xref_set_key(page.xref, "Contents", f"{contents} 0 R")
        return pdf.tobytes()


@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize("extra", [True, False])
def test_matching_color_planes_keep_distinct_masks(reverse, extra):
    with fitz.open(stream=layers(reverse, extra), filetype="pdf") as pdf:
        extractor = ImagesExtractor(pdf[0])
        raw = sorted(extractor.extract_images(), key=lambda x: x["bbox"][0])
    assert len(raw) == 2 + extra
    for image, width, alpha in zip(raw, [120, 220, 120], [0, 255, 0]):
        with Image.open(BytesIO(image["image"])) as bitmap:
            assert bitmap.size == (width, 80)
            assert bitmap.mode == "RGBA"
            assert bitmap.getpixel((0, 0))[-1] == alpha
            assert bitmap.getpixel((1, 0))[-1] == 255 - alpha
    if extra:
        assert raw[-1]["rotation"] in (90, 270)


def test_paints_need_no_pixel_hash_lookup(monkeypatch):
    with fitz.open(stream=layers(), filetype="pdf") as pdf:
        def forbidden(*args, **kwargs):
            pytest.fail("a pixel digest cannot tell these resources apart")

        monkeypatch.setattr(fitz.Page, "get_image_rects", forbidden)
        page = pdf[0]
        items = page.get_images(full=True)
        placements = ImagesExtractor(page)._placements(items)
        assert [paint.resource[7] for paint in placements] == ["Left", "Right"]


@pytest.mark.parametrize("change", ["size", "count", "unknown", "malformed"])
def test_do_not_guess_when_metadata_and_paint_differ(change, monkeypatch):
    with fitz.open(stream=layers(), filetype="pdf") as pdf:
        page = pdf[0]
        items = page.get_images(full=True)
        infos = page.get_image_info()
        if change == "size":
            infos[0]["width"] += 1
        elif change == "count":
            infos.pop()
        else:
            name = b"/Else" if change == "unknown" else b"3"
            monkeypatch.setattr(page, "read_contents", lambda: name + b" Do /Right Do")
        monkeypatch.setattr(page, "get_image_info", lambda **kwargs: infos)
        assert ImagesExtractor(page)._direct_occurrences(items) is None
