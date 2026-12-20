"""Carry marked picture descriptions into Word and saved layouts."""

from io import BytesIO

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.image.ImagesExtractor import ImagesExtractor


def tagged(*, alt=None, actual=None, kids=False, body=None, child="2", page_number=None):
    with fitz.open() as pdf:
        page = pdf.new_page(width=240, height=200)
        picture = fitz.Pixmap(fitz.csRGB, (0, 0, 50, 30), False)
        picture.clear_with(60)
        image = page.insert_image((20, 40, 70, 70), pixmap=picture)
        pdf.xref_set_key(page.xref, "Resources", f"<< /XObject << /Photo {image} 0 R >> >>")
        if body is None:
            body = b"/Figure << /MCID 2 /Lang (en) >> BDC " + PAINT + b" EMC"
        pdf.update_stream(page.get_contents()[0], body)
        pdf.xref_set_key(page.xref, "StructParents", "5")

        root, element, leaf = [pdf.get_new_xref() for _ in range(3)]
        props = "".join(f"/{key} {fitz.get_pdf_str(value)}"
                        for key, value in [("Alt", alt), ("ActualText", actual)] if value is not None)
        source = page.xref if page_number is None else page_number
        pdf.update_object(element, f"<< /Type /StructElem /S /Figure /P {root} 0 R "
                                   f"/Pg {source} 0 R /K {child} {props} >>")
        nums = f"/Nums [5 [null null {element} 0 R]]"
        pdf.update_object(leaf, f"<< /Limits [5 5] {nums} >>")
        tree = f"/Kids [{leaf} 0 R]" if kids else nums
        pdf.update_object(root, f"<< /Type /StructTreeRoot /K [{element} 0 R] /ParentTree << {tree} >> >>")
        pdf.xref_set_key(pdf.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
        return pdf.tobytes()


PAINT = b"q 50 0 0 30 20 130 cm /Ph#6fto Do Q"


@pytest.mark.parametrize("child", ["2", "[2]", "<</Type/MCR/MCID 2>>"])
@pytest.mark.parametrize("kids", [True, False])
def test_prefer_alternative_description_for_one_figure(child, kids):
    description = "Résumé — 温度 & <mass>"
    data = tagged(alt=description, actual="Replacement", kids=kids, child=child)
    with fitz.open(stream=data, filetype="pdf") as pdf:
        page = pdf[0]
        source = page.read_contents()
        raw, = ImagesExtractor(page).extract_images()
        assert raw["description"] == description
        assert page.read_contents() == source


@pytest.mark.parametrize("restore", [True, False])
def test_replacement_text_is_alt_text_and_does_not_change_layout(restore, tmp_path):
    data = tagged(actual="Density\f plot")
    out = BytesIO()
    with Converter(stream=data) as cv:
        if restore:
            saved = tmp_path / "layout.json"
            cv.parse()
            cv.serialize(saved)
            with Converter(stream=data) as new:
                new.deserialize(saved)
                new.make_docx(out)
        else:
            cv.convert(out, image_format="jpeg")
    body = Document(out).element.body
    assert body.xpath(".//wp:docPr/@descr") == ["Density plot"]
    assert not body.xpath(".//w:t/text()")


@pytest.mark.parametrize("options", [
    {"child": "[2 3]"},
    {"child": "3"},
    {"page_number": 1},
    {"body": b"/Artifact BMC " + PAINT + b" EMC"},
    {"body": b"/P << /MCID 2 >> BDC BT ET " + PAINT + b" EMC"},
    {"body": b"/P << /MCID 2 >> BDC " + PAINT + b" " + PAINT + b" EMC"},
    {"body": b"/P << /MCID 2 >> BDC " + PAINT + b" EMC q 1 0 0 1 80 0 cm " + PAINT + b" Q"},
    {"body": b"/P << /MCID 2 >> BDC " + PAINT},
])
def test_do_not_apply_shared_or_unrelated_text(options):
    data = tagged(alt="Not this photo", **options)
    with fitz.open(stream=data, filetype="pdf") as pdf:
        images = ImagesExtractor(pdf[0]).extract_images()
        assert images and not any(image.get("description") for image in images)


@pytest.mark.parametrize("new_tree", ["null", "<< /Nums [] >>", "<< /Nums [5 20] >>"])
def test_missing_or_invalid_number_tree_does_not_drop_picture(new_tree):
    with fitz.open(stream=tagged(alt="Label"), filetype="pdf") as pdf:
        root = int(pdf.xref_get_key(pdf.pdf_catalog(), "StructTreeRoot")[1].split()[0])
        pdf.xref_set_key(root, "ParentTree", new_tree)
        raw, = ImagesExtractor(pdf[0]).extract_images()
        assert raw["image"] and not raw.get("description")


@pytest.mark.parametrize("properties", [
    b"/MCID 2 /Layout << /BBox [1 2 3 4] >>",
    b"/MCID 2 /Other [<< /MCID 8 >> (not >> a key)]",
    b"/Lang (en) /MC#49D 2 /Layout << /MCID 3 >>",
    b"/Nested << /MCID 7 >> /MCID 2",
])
def test_direct_tag_survives_composite_values(properties):
    body = b"/Figure << " + properties + b" >> BDC " + PAINT + b" EMC"
    data = tagged(alt="Tagged correctly", body=body)
    output = BytesIO()
    with Converter(stream=data) as converter:
        converter.convert(output)
    assert Document(output).element.body.xpath(".//wp:docPr/@descr") == ["Tagged correctly"]


@pytest.mark.parametrize("properties", [
    b"/Nested << /MCID 2 >>",
    b"/Layout [<< /MCID 2 >>]",
    b"/Wrong /MCID 2",
    b"/MCID 2 /MCID 2",
    b"/MCID 2 /UnfinishedKey",
    b"/MCID [2]",
    b"/MCID 2.0",
    b"/MCID 2 /Other [ 3 >> ]",
])
def test_ambiguous_or_indirect_keys_leave_description_unset(properties):
    from pdf2docx.image.ContentStream import marked_images

    stream = b"/Figure << " + properties + b" >> BDC " + PAINT + b" EMC"
    assert not list(marked_images(stream))


@pytest.mark.parametrize("extra", [
    b"/Figure << /MCID 2 >> BDC /Other Do EMC",
    b"/P << /MCID 2 >> BDC BT (Words) Tj ET EMC",
    b"/P << /MCID 2 >> BDC",
])
def test_reused_identifier_does_not_attach_shared_description(extra):
    from pdf2docx.image.ContentStream import marked_images

    first = b"/Figure << /MCID 2 >> BDC " + PAINT + b" EMC "
    other = b"/Figure << /MCID 7 >> BDC /Independent Do EMC "
    assert list(marked_images(first + other + extra)) == [(b"Independent", 7)]
    assert not list(marked_images(first + extra + b" EMC " + first))


def test_unclosed_properties_never_supply_a_description():
    from pdf2docx.image.ContentStream import marked_images

    assert not list(marked_images(b"/Figure << /MCID 2 BDC /Photo Do EMC"))


def test_nested_identifier_cannot_replace_a_different_direct_identifier():
    from pdf2docx.image.ContentStream import marked_images

    stream = b"/Figure << /MCID 1 /Other << /MCID 2 >> >> BDC " + PAINT + b" EMC"
    assert list(marked_images(stream)) == [(b"Photo", 1)]
    data = tagged(alt="Belongs to identifier two", body=stream)
    with fitz.open(stream=data, filetype="pdf") as pdf:
        raw, = ImagesExtractor(pdf[0]).extract_images()
        assert not raw.get("description")
