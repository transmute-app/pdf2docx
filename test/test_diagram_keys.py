"""Detached strokes in a diagram key remain visible between editable labels."""

from io import BytesIO
import json
from zipfile import ZipFile

from docx import Document
from PIL import Image
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.shape.Path import Path
from pdf2docx.shape.Paths import Paths


def _key(curve=False):
    with fitz.open() as pdf:
        page = pdf.new_page(width=400, height=250)
        for x, label in zip([40, 154, 268], ["Alpha", "Beta", "Gamma"]):
            page.draw_rect((x, 60, x + 80, 90))
            page.insert_text((x + 14, 79), label)
        page.draw_line((126, 75), (148, 75))
        page.draw_line((262, 75), (240, 75), color=(1, 0, 0))
        if curve:
            page.draw_circle((190, 160), 25)
        return pdf.tobytes()


@pytest.mark.parametrize("curve", [False, True])
def test_key_preserves_both_colors_positions_and_labels(curve):
    source = _key(curve)
    with Converter(stream=source) as pdf:
        pdf.parse()
        left, right = sorted(pdf.pages[0].float_images, key=lambda i: i.bbox.x0)
        assert left.bbox.x0 == pytest.approx(126, abs=1)
        assert right.bbox.x0 == pytest.approx(240, abs=1)
        for stroke in left, right:
            assert (stroke.bbox.y0 + stroke.bbox.y1) / 2 == 75
        data = json.loads(json.dumps(pdf.store()))

    out = BytesIO()
    with Converter(stream=source) as pdf:
        pdf.restore(data)
        pdf.make_docx(out)
    body = Document(out).element.body
    assert len(body.xpath(".//wp:anchor")) == 2
    words = body.xpath(".//w:t/text()")
    for label in ("Alpha", "Beta", "Gamma"):
        assert words.count(label) == 1
    colors = []
    with ZipFile(out) as archive:
        for name in archive.namelist():
            if not name.startswith("word/media/"):
                continue
            with Image.open(BytesIO(archive.read(name))) as image:
                if image.width > 5 * image.height:
                    colors.append(image.convert("RGB").getpixel((image.width // 2, image.height // 2)))
    assert sorted(colors) == [(0, 0, 0), (255, 0, 0)]


def test_ignore_images_keeps_key_labels():
    out = BytesIO()
    with Converter(stream=_key()) as pdf:
        pdf.convert(out, ignore_images=True)
    body = Document(out).element.body
    assert not body.xpath(".//w:drawing")
    assert "Beta" in body.xpath(".//w:t/text()")


@pytest.mark.parametrize("left,right,y", [
    (55, 80, 75), (120, 154, 75), (126, 148, 64), (138, 148, 75), (115, 148, 75),
])
def test_underlines_grid_edges_and_distant_rules_are_not_anchors(left, right, y):
    with fitz.open() as pdf:
        page = pdf.new_page()
        for x in (40, 154):
            page.draw_rect((x, 60, x + 80, 90))
        page.draw_line((left, y), (right, y))
        paths = Paths([Path(raw) for raw in page.get_cdrawings()])
        assert not list(paths._legend_lines())
