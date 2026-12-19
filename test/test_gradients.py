"""Smooth clipped backgrounds must not behave like rows of a table."""

from io import BytesIO
from zipfile import ZipFile

from docx import Document
from PIL import Image
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.image.Gradients import _bands, extract_gradients


def _source(*, vertical=False, reverse=False, extra="", clip="35 40 86 50", outside=False):
    with fitz.open() as pdf:
        page = pdf.new_page(width=300, height=150)
        # These nested clip paths are narrower than the actual painted strips.
        commands = ["q 30 42 220 42 re W n", f"q {clip} re W n"]
        for i in range(60):
            j = 59 - i if reverse else i
            rect = f"{30 + 2 * j} 20 2 96" if vertical else f"20 {20 + 2 * j} 210 2"
            commands.append(f"1 {0.35 + j * .01:.2f} 0.3 rg {rect} re f")
        commands.extend(["Q Q", extra])
        stream = pdf.get_new_xref()
        pdf.update_object(stream, "<<>>")
        pdf.update_stream(stream, "\n".join(commands).encode())
        pdf.xref_set_key(page.xref, "Contents", f"{stream} 0 R")
        if not outside:
            page.insert_text((44, 90), "Editable")
        page.insert_text((175, 90), "Adjacent")
        return pdf.tobytes()


@pytest.mark.parametrize("vertical", [False, True])
@pytest.mark.parametrize("reverse", [False, True])
def test_only_the_visible_gradient_is_anchored(vertical, reverse):
    out = BytesIO()
    with Converter(stream=_source(vertical=vertical, reverse=reverse)) as converter:
        converter.convert(out, image_format="png")
        background, = converter.pages[0].float_images
        assert tuple(background.bbox) == pytest.approx((35, 66, 121, 108))
    body = Document(out).element.body
    assert len(body.xpath(".//wp:anchor")) == 1
    text = body.xpath(".//w:t/text()")
    assert text.count("Editable") == text.count("Adjacent") == 1
    with ZipFile(out) as archive:
        name, = [n for n in archive.namelist() if n.startswith("word/media/")]
        with Image.open(BytesIO(archive.read(name))) as image:
            red, green, blue = image.convert("RGB").getextrema()
            assert red[0] > 240 and green[1] - green[0] > 30
            assert blue[0] > 60  # no duplicated black text


@pytest.mark.parametrize("option", [{"ignore_images": True}, {"ocr": 2}])
def test_text_only_modes_skip_painting_but_drop_gradient_shapes(option, monkeypatch):
    def no_render(*args, **kwargs):
        pytest.fail("unexpected gradient rendering")

    monkeypatch.setattr(fitz.Page, "get_pixmap", no_render)
    with Converter(stream=_source(extra="0 G 4 10 m 205 10 l S")) as converter:
        page = converter.fitz_doc[0]
        paths, images = extract_gradients(page, page.get_cdrawings(), converter.default_settings | option)
        assert [d["type"] for d in paths] == ["s"]
        assert not images


def test_fully_clipped_bands_are_invisible():
    with Converter(stream=_source(clip="255 10 10 20", outside=True)) as converter:
        page = converter.fitz_doc[0]
        assert extract_gradients(page, page.get_cdrawings(), converter.default_settings) == ([], [])


@pytest.mark.parametrize("mode", ["short", "uniform", "gaps", "lengths", "strokes", "abrupt"])
def test_ordinary_rules_rows_and_bars_are_not_gradients(mode):
    with fitz.open() as pdf:
        page = pdf.new_page()
        for i in range(8 if mode == "short" else 30):
            y = 40 + (i * 3 if mode == "gaps" else i * 2)
            end = 200 + (i if mode == "lengths" else 0)
            fill = (1, .5 if mode == "uniform" else i / 30, .3)
            if mode == "abrupt":
                fill = (i % 2, i / 30, .3)
            page.draw_rect((40, y, end, y + 2), color=(0, 0, 0) if mode == "strokes" else None,
                           fill=fill)
        assert not list(_bands(page.get_cdrawings()))
