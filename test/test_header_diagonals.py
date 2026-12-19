"""A sloping grid heading must not turn its table into a single illustration."""

from io import BytesIO
import json
from pathlib import Path as FilePath
from zipfile import ZipFile

from docx import Document
from PIL import Image
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.shape.Paths import Paths
from pdf2docx.shape.Path import Path


def _source(lines=2, labels=True, rectangles=False):
    with fitz.open() as pdf:
        page = pdf.new_page(width=460, height=310)
        for x in (40, 180, 300, 420):
            if rectangles:
                page.draw_rect((x - .25, 60, x + .25, 230), color=None, fill=(0, 0, 0))
            else:
                page.draw_line((x, 60), (x, 230))
        for y in (60, 130, 180, 230):
            if rectangles:
                page.draw_rect((40, y - .25, 420, y + .25), color=None, fill=(0, 0, 0))
            else:
                page.draw_line((40, y), (420, y))
        for start in [(40, 75), (66, 60)][:lines]:
            page.draw_line(start, (178, 127), color=(1, 0, 0), width=1)
        if labels:
            page.insert_text((120, 76), "Group")
            page.insert_text((47, 118), "Period")
        for x, y, value in [(192, 96, "Sales"), (312, 96, "Returns"),
                            (55, 153, "April"), (195, 153, "400"), (315, 153, "12"),
                            (55, 203, "May"), (195, 203, "700"), (315, 203, "18")]:
            page.insert_text((x, y), value)
        return pdf.tobytes()


@pytest.mark.parametrize("lines,labels,rectangles", [(2, True, True), (1, False, False)])
def test_editable_grid_keeps_only_the_diagonals_as_an_anchor(lines, labels, rectangles):
    source = _source(lines, labels, rectangles)
    with Converter(stream=source) as pdf:
        table, = pdf.extract_tables()
        assert table[-1] == ["May", "700", "18"]
        assert table[0][1:] == ["Sales", "Returns"]
        if labels:
            assert table[0][0].split() == ["Group", "Period"]
        else:
            assert table[0][0] == ""
        image, = pdf.pages[0].float_images
        assert fitz.Rect(40, 60, 180, 130).contains(image.bbox)
        layout = json.loads(json.dumps(pdf.store()))

    out = BytesIO()
    with Converter(stream=source) as pdf:
        pdf.restore(layout)
        pdf.make_docx(out)
    result = Document(out)
    grid, = result.tables
    assert grid.cell(2, 1).text == "700"
    assert len(result.element.body.xpath(".//wp:anchor")) == 1
    with ZipFile(out) as archive:
        name, = [n for n in archive.namelist() if n.startswith("word/media/")]
        with Image.open(BytesIO(archive.read(name))) as picture:
            # Red lines, white background and no black labels or borders.
            red, green, blue = picture.convert("RGB").getextrema()
            assert red[0] > 240 and green[0] < 30 and blue[0] < 30


def test_split_corner_in_the_multipage_sample():
    source = FilePath(__file__).parent / "samples" / "demo-table-empty-cell.pdf"
    with Converter(source) as pdf:
        table, = pdf.extract_tables(pages=[1], include_metadata=True)
        assert table["kind"] == "lattice"
        assert len(table["rows"]) == 11
        assert all(len(row) == 4 for row in table["rows"])
        assert "服务类型" in table["rows"][0][0]
        assert "费率" in table["rows"][0][0]
        assert table["rows"][1][1].strip() == "1.500%"
        assert table["rows"][-1][-1].strip() == "0.004%"


def test_ignore_pictures_leaves_the_same_rows():
    with Converter(stream=_source()) as pdf:
        expected = pdf.extract_tables()
        assert pdf.extract_tables(ignore_images=True) == expected
        assert not pdf.pages[0].float_images


@pytest.mark.parametrize("kind", ["curve", "other_cell", "chart", "small", "many", "heavy", "disjoint"])
def test_unrelated_drawings_are_not_split(kind):
    with fitz.open() as document:
        page = document.new_page()
        if kind != "chart":
            for x in (40, 180, 300):
                page.draw_line((x, 60), (x, 180))
            for y in (60, 130, 180):
                page.draw_line((210 if kind == "disjoint" else 40, y), (300, y))
        if kind == "curve":
            page.draw_circle((100, 90), 25)
        elif kind == "other_cell":
            page.draw_line((180, 130), (300, 180))
        elif kind == "small":
            page.draw_line((44, 62), (52, 70))
        else:
            for i in range(3 if kind == "many" else 1):
                page.draw_line((40 + 10 * i, 60), (180, 130), width=5 if kind == "heavy" else 1)
        paths = Paths([Path(raw) for raw in page.get_cdrawings()])
        assert paths._diagonal_header() is None
