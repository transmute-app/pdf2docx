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


@pytest.mark.parametrize("repeat", [False, True])
def test_same_color_different_masks_inside_nested_forms(repeat, monkeypatch):
    with fitz.open(stream=layers(), filetype="pdf") as inner, fitz.open() as middle, fitz.open() as pdf:
        subpage = middle.new_page(width=320, height=200)
        subpage.show_pdf_page(subpage.rect, inner, 0)
        page = pdf.new_page(width=320, height=400)
        page.show_pdf_page(fitz.Rect(0, 0, 320, 200), middle, 0)
        if repeat:
            page.show_pdf_page(fitz.Rect(0, 200, 320, 400), middle, 0)

        def forbidden(*args, **kwargs):
            pytest.fail("the form tree identifies each differently masked resource")

        monkeypatch.setattr(fitz.Page, "get_image_rects", forbidden)
        images = ImagesExtractor(page).extract_images()
        ordered = sorted(images, key=lambda image: (image["bbox"][1], image["bbox"][0]))
        assert [raw["width"] for raw in ordered] == [120, 220] * (1 + repeat)
        assert all(Image.open(BytesIO(raw["image"])).mode == "RGBA" for raw in images)


@pytest.mark.parametrize("unique", [True, False])
def test_form_names_are_local_to_their_owner(unique, monkeypatch):
    with fitz.open() as doc:
        page = doc.new_page(width=300, height=250)
        for i, color in enumerate((28, 181)):
            with fitz.open() as pdf:
                source = pdf.new_page(width=120, height=100)
                width = 120 + i * 30 if unique else 120
                picture = fitz.Pixmap(fitz.csRGB, (0, 0, width, 100), False)
                picture.clear_with(color)
                xref = source.insert_image(source.rect, pixmap=picture, keep_proportion=False)
                pdf.xref_set_key(source.xref, "Resources", f"<< /XObject << /Logo {xref} 0 R >> >>")
                pdf.update_stream(source.get_contents()[0], b"q 120 0 0 100 0 0 cm /Logo Do Q")
                page.show_pdf_page(fitz.Rect(20, i * 120, 140, i * 120 + 100), pdf, 0)

        def forbidden(*args, **kwargs):
            pytest.fail("qualified resource names or sizes identify both pictures")

        monkeypatch.setattr(fitz.Page, "get_image_rects", forbidden)
        images = sorted(ImagesExtractor(page).extract_images(), key=lambda raw: raw["bbox"][1])
        assert [Image.open(BytesIO(raw["image"])).getpixel((1, 1))[0] for raw in images] == [28, 181]


@pytest.mark.parametrize("reason", ["pattern", "inline", "font"])
def test_do_not_use_form_metadata_if_other_image_sources_exist(reason, monkeypatch):
    with fitz.open(stream=layers(), filetype="pdf") as source, fitz.open() as doc:
        page = doc.new_page(width=320, height=200)
        ref = page.show_pdf_page(page.rect, source, 0)
        if reason == "pattern":
            doc.xref_set_key(ref, "Resources/Pattern", "<<>>")
        elif reason == "inline":
            doc.update_stream(ref, doc.xref_stream(ref) + b"\nBI /W 1 /H 1 /BPC 8 /CS /G ID x EI")
        else:
            monkeypatch.setattr(page, "get_fonts", lambda: [(42, "", "Type3")])
        assert not ImagesExtractor(page)._unambiguous_resource_page(allow_forms=True)


def test_unknown_cyclic_or_excessive_form_trees_fall_back():
    from types import SimpleNamespace
    from pdf2docx.image.ContentStream import form_paints

    forms = [(1, "F", 0, ()), (1, "Loop", 1, ())]
    streams = {1: b"/Loop Do"}
    page = SimpleNamespace(read_contents=lambda: b"/F Do /F Do", get_xobjects=lambda: forms,
                           parent=SimpleNamespace(xref_stream=streams.get))
    items = [(4, None, 10, 5, 8, "RGB", "", "Logo", "", 1)]
    assert form_paints(page, items, 10) is None
    streams[1] = b"/Unknown Do"
    assert form_paints(page, items, 10) is None
    streams[1] = b"/Logo Do"
    assert form_paints(page, items, 1) is None
    assert form_paints(page, items, 2) == [4, 4]
