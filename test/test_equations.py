"""Preserve standalone formulas without turning prose or table rows into pictures."""

from io import BytesIO
from zipfile import ZipFile

from docx import Document
from PIL import Image
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.page.RawPageFitz import RawPageFitz


def fraction(*, obstacle=None, rule=True, offset=0):
    with fitz.open() as pdf:
        page = pdf.new_page(width=400, height=300)
        page.insert_text((40, 52), "Compute the mean of two values.", fontsize=14)
        page.insert_text((150, 154), "x =", fontsize=14)
        page.insert_text((176, 140), "a + b", fontsize=12)
        page.insert_text((186 + offset, 165), "2", fontsize=12)
        if rule:
            page.draw_line((173, 148), (206, 148), width=0.6)
        if obstacle == "cell":
            page.insert_text((265, 155), "Total", fontsize=12)
        if obstacle == "line":
            page.draw_line((50, 149), (370, 149), width=1)
        if obstacle == "link":
            page.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(140, 122, 218, 170),
                              "uri": "https://example.com"})
        if obstacle == "image":
            image = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 12, 12), False)
            image.clear_with(100)
            page.insert_image((180, 120, 192, 132), pixmap=image)
        if obstacle == "number":
            page.insert_text((340, 154), "(1)", fontsize=12)
        page.insert_text((40, 242), "This paragraph stays editable.", fontsize=12)
        if obstacle == "rotation":
            page.set_rotation(90)
        return pdf.tobytes()


def formulas(data, **options):
    with Converter(stream=data) as cv:
        raw = RawPageFitz(cv.fitz_doc[0]).extract_raw_dict(**{
            **cv.default_settings, "rasterize_equations": True, **options,
        })
        return [block for block in raw["blocks"] if block.get("description") == "Displayed equation"]


@pytest.mark.parametrize("mode", ["regular", "batched", "worker", "restored"])
def test_stacked_fraction_keeps_ink_and_editable_neighbors(mode, tmp_path):
    source = fraction(obstacle="number")
    out = tmp_path / "formula.docx"
    settings = {"rasterize_equations": True, "image_max_dpi": 144}
    with Converter(stream=source) as cv:
        if mode == "batched":
            cv.convert_batched(out, batch_size=1, **settings)
        elif mode == "restored":
            cv.parse(**settings)
            with Converter(stream=source) as restored:
                restored.restore(cv.store())
                restored.make_docx(out)
        else:
            cv.convert(out, multi_processing=mode == "worker", cpu_count=1, **settings)
    body = Document(out).element.body
    assert body.xpath(".//wp:docPr/@descr") == ["Displayed equation"]
    text = "".join(body.xpath(".//w:t/text()"))
    assert "Compute the mean" in text and "stays editable." in text
    assert "(1)" in text and "a + b" not in text and "x =" not in text
    assert not body.xpath(".//w:tbl | .//w:pBdr")
    number, = body.xpath('.//w:r[w:t="(1)"]')
    shift, = number.xpath("./w:rPr/w:position/@w:val")
    assert int(shift) == pytest.approx(34, abs=1)
    with ZipFile(out) as package:
        name, = [name for name in package.namelist() if name.startswith("word/media/")]
        with Image.open(BytesIO(package.read(name))) as image:
            assert 121 <= image.width <= 130
            assert 90 <= image.height <= 98
            # The numerator, the rule and the denominator are all visible.
            gray = image.convert("L")
            for top, bottom in ((4, 37), (44, 52), (61, 89)):
                assert gray.crop((55, top, 117, bottom)).getextrema()[0] < 150


@pytest.mark.parametrize("options", [
    {"rasterize_equations": False}, {"ignore_images": True}, {"ocr": 2},
])
def test_explicit_text_and_image_settings_take_precedence(options):
    assert not formulas(fraction(), **options)


@pytest.mark.parametrize("case", [
    {"rule": False}, {"offset": 8}, {"obstacle": "link"}, {"obstacle": "rotation"},
    {"obstacle": "image"}, {"obstacle": "line"}, {"obstacle": "cell"},
])
def test_ambiguous_boundaries_are_not_cropped(case):
    assert not formulas(fraction(**case))


def test_default_keeps_fraction_as_text():
    with Converter(stream=fraction()) as cv:
        out = BytesIO()
        cv.convert(out)
    body = Document(out).element.body
    assert "a + b" in "".join(body.xpath(".//w:t/text()"))
    assert not body.xpath(".//wp:docPr")


@pytest.mark.parametrize("face", ["CambriaMath", "ABCDEF+CMMI10", "STIXTwoMath-Regular"])
def test_math_font_recognition_targets_displays_only(face):
    with fitz.open() as doc:
        page = doc.new_page(width=400, height=320)
        page.insert_text((30, 65), "Inline x = y stays editable.")
        page.insert_text((149, 123), "x = y")
        page.insert_text((50, 191), "This paragraph stays editable.")
        # Exercise font-name matching without relying on an installed font.
        doc.xref_set_key(page.get_fonts()[0][0], "BaseFont", "/" + face)
        data = doc.tobytes()
    formula, = formulas(data)
    assert 100 < formula["bbox"][1] < formula["bbox"][3] < 140
    with Converter(stream=data) as cv:
        out = BytesIO()
        cv.convert(out, rasterize_equations=True)
    body = Document(out).element.body
    text = "".join(body.xpath(".//w:t/text()"))
    assert text.count("x = y") == 1 and "Inline" in text and "paragraph" in text
