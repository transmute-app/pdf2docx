"""A table, a hyperlink and a vector picture displayed on rotated pages."""

from io import BytesIO
from zipfile import ZipFile

from docx import Document
from PIL import Image
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.shape.Paths import displayed_drawings


def grid(angle, *, graphic=False):
    """The same upright content, encoded at each of the four page rotations."""
    with fitz.open() as doc:
        page = doc.new_page(width=340 if angle % 180 else 520,
                            height=520 if angle % 180 else 340)
        page.set_rotation(angle)
        matrix = page.derotation_matrix
        page.set_rotation(0)

        def point(x, y):
            return fitz.Point(x, y) * matrix

        page.draw_rect(fitz.Rect(246, 76, 454, 120) * matrix, fill=(1, 1, 0), color=None)
        for x in (246, 350, 454):
            page.draw_line(point(x, 76), point(x, 164))
        for y in (76, 120, 164):
            page.draw_line(point(246, y), point(454, y))
        for index, label in enumerate(("Place", "Units", "North", "17")):
            page.insert_text(point(258 + 104 * (index % 2), 100 + 44 * (index // 2)),
                             label, fontsize=12, rotate=angle)
        page.insert_text(point(60, 240), "Open", fontsize=12, rotate=angle)
        page.draw_rect(fitz.Rect(60, 242, 89, 243) * matrix, fill=(0, 0, 1), color=None)
        page.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(60, 228, 89, 242) * matrix,
                          "uri": "https://example.com"})
        if graphic:
            page.draw_circle(point(70, 98), 22, color=None, fill=(1, 0, 0))
        page.set_rotation(angle)
        return doc.tobytes()


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize("ignore_images", [True, False])
def test_displayed_grid_keeps_cells_fills_and_links(angle, ignore_images):
    data = grid(angle)
    with Converter(stream=data) as cv:
        record, = cv.extract_tables(include_metadata=True, ignore_images=ignore_images)
        assert record["bbox"] == [246, 76, 454, 164]
        assert record["rows"] == [["Place", "Units"], ["North", "17"]]
        saved = cv.store()
    with Converter(stream=data) as restored:
        restored.restore(saved)
        assert restored.pages[0].extract_tables(include_metadata=True) == [record]
        out = BytesIO()
        restored.make_docx(out)
    body = Document(out).element.body
    assert body.xpath(".//w:shd/@w:fill") == ["FFFF00", "FFFF00"]
    assert body.xpath(".//w:hyperlink//w:t/text()") == ["Open"]
    assert body.xpath(".//w:hyperlink//w:color/@w:val") == ["0000FF"]


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_vector_contour_and_raster_clip_use_the_same_coordinates(angle):
    out = BytesIO()
    with Converter(stream=grid(angle, graphic=True)) as cv:
        cv.convert(out)
    body = Document(out).element.body
    assert len(body.xpath(".//w:drawing")) == 1
    assert "North" in body.xpath(".//w:tc//w:t/text()")
    with ZipFile(out) as package:
        media, = [name for name in package.namelist() if name.startswith("word/media/")]
        with Image.open(BytesIO(package.read(media))) as image:
            assert image.width == image.height
            assert 168 <= image.width <= 184
            middle = image.width // 2
            assert image.getpixel((middle, middle)) == (255, 0, 0)
            assert image.getpixel((0, 0)) == (255, 255, 255)


@pytest.mark.parametrize("angle", [90, 180, 270])
def test_quad_corner_order_and_rectangle_orientation_survive(angle):
    with fitz.open() as pdf:
        page = pdf.new_page(width=340, height=550)
        page.draw_quad(fitz.Quad((20, 300), (180, 304), (18, 350), (178, 354)))
        page.draw_rect((55, 95, 195, 145))
        page.set_rotation(angle)
        source = page.get_cdrawings()
        quad, rectangle = displayed_drawings(source, page)
        assert quad["items"][0][0] == "qu"
        for point, original in zip(quad["items"][0][1], source[0]["items"][0][1]):
            assert point == tuple(fitz.Point(original) * page.rotation_matrix)
        assert rectangle["items"][0][1] == tuple(fitz.Rect(55, 95, 195, 145) * page.rotation_matrix)
        assert rectangle["items"][0][2:] == source[1]["items"][0][2:]
        assert source == page.get_cdrawings()
