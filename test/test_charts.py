"""Dense bar charts should not become tables with rows smaller than their labels."""

from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from docx import Document
from docx.oxml.ns import qn
from PIL import Image
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.image.Charts import _chart_panels


def draw_bars(page, vertical=False, equal=False):
    for i in range(17):
        offset = 49 + 9 * i
        length = 50 if equal else 50 + 6 * i
        if vertical:
            box = (offset, 215 - length, offset + 7, 215)
        else:
            box = (44, offset, 44 + length, offset + 7)
        page.draw_rect(box, fill=(0.1, 0.4, 0.8), color=None)
        page.insert_text((48, offset + 6), f"Row {i}", fontsize=6)


def report(*, vertical=False, equal=False, linked=False, crossing=False, large=False):
    with fitz.open() as pdf:
        page = pdf.new_page(width=280, height=300)
        page.draw_rect((35, 40, 230, 230), fill=(1, 1, 1), color=None)
        draw_bars(page, vertical, equal)
        if linked:
            page.insert_link({
                "kind": fitz.LINK_URI, "uri": "https://example.org", "from": fitz.Rect(40, 44, 80, 57)
            })
        if crossing:
            page.insert_text((16, 62), "Crosses into the chart", fontsize=8)
        if large:
            page.insert_text((120, 75), "Heading", fontsize=14)
        page.insert_text((35, 260), "Figure 1. Rainfall")
        return pdf.tobytes()


@pytest.mark.parametrize("vertical", [True, False])
@pytest.mark.parametrize("mode", ["regular", "restored", "batched"])
def test_chart_is_one_picture_with_labels_and_an_editable_caption(tmp_path, vertical, mode):
    out = tmp_path / "chart.docx"
    data = report(vertical=vertical)
    with Converter(stream=data) as pdf:
        if mode == "batched":
            pdf.convert_batched(out, image_max_dpi=144)
        elif mode == "restored":
            pdf.parse(image_max_dpi=144)
            with Converter(stream=data) as restored:
                restored.restore(pdf.store())
                restored.make_docx(out)
        else:
            pdf.convert(out, image_max_dpi=144)
    root = Document(out).element.body
    [description] = root.xpath(".//wp:docPr/@descr")
    assert "Row 0" in description and "Row 16" in description
    assert "Rainfall" not in description
    assert "".join(t.text for t in root.iter(qn("w:t"))) == "Figure 1. Rainfall"
    assert not root.xpath(".//w:tbl")
    with ZipFile(out) as package:
        [media] = [p for p in package.namelist() if p.startswith("word/media/")]
        with Image.open(BytesIO(package.read(media))) as chart:
            assert chart.size == (390, 380)
            assert chart.getbbox() is not None


@pytest.mark.parametrize("options", [{"equal": True}, {"linked": True}, {"crossing": True}, {"large": True}])
def test_other_content_is_not_flattened(options):
    out = BytesIO()
    with Converter(stream=report(**options)) as pdf:
        pdf.convert(out)
    root = Document(out).element.body
    assert not root.xpath(".//wp:docPr/@descr")
    assert "Row" in "".join(t.text for t in root.iter(qn("w:t")))


def test_bar_chart_detection_can_be_disabled():
    with Converter(stream=report()) as pdf:
        pdf.parse(rasterize_bar_charts=False)
        assert "Row" in str(pdf.store())


def test_underlines_do_not_form_a_chart():
    path = Path(__file__).parent / "samples" / "demo-table-close-underline.pdf"
    with fitz.open(path) as pdf:
        panels, _ = _chart_panels(pdf[0].get_cdrawings())
    assert not panels


def test_skip_chart_without_discarding_labels():
    output = BytesIO()
    with Converter(stream=report()) as converter:
        converter.convert(output, ignore_images=True)
    body = Document(output).element.body
    text = "".join(t.text for t in body.iter(qn("w:t")))
    assert "Figure 1. Rainfall" in text
    assert all(f"Row {i}" in text for i in range(17))
    assert not body.xpath(".//w:drawing")


@pytest.mark.parametrize("inner", [True, False])
@pytest.mark.parametrize("ignore_images", [True, False])
def test_dashboard_keeps_table_and_caption_editable(inner, ignore_images):
    with fitz.open() as pdf:
        page = pdf.new_page(width=500, height=600)
        page.draw_rect((10, 10, 450, 500), color=None, fill=(1, 1, 1))
        if inner:
            page.draw_rect((35, 40, 230, 230), color=None, fill=(1, 1, 1))
        draw_bars(page)
        page.insert_text((35, 255), "Quarterly report", fontsize=9)
        for x in (40, 140, 240):
            page.draw_line((x, 280), (x, 340))
        for y in (280, 310, 340):
            page.draw_line((40, y), (240, y))
        rows = [["City", "Total"], ["Austin", "483"]]
        for i, row in enumerate(rows):
            for j, word in enumerate(row):
                page.insert_text((50 + 100 * j, 299 + 30 * i), word, fontsize=9)
        data = pdf.tobytes()

    out = BytesIO()
    with Converter(stream=data) as cv:
        assert cv.extract_tables(ignore_images=ignore_images) == [rows]
        cv.convert(out, ignore_images=ignore_images)
    doc = Document(out)
    assert "Quarterly report" in [p.text for p in doc.paragraphs]
    [table] = doc.tables
    assert [[cell.text.strip() for cell in row.cells] for row in table.rows] == rows
    descriptions = doc.element.body.xpath(".//wp:docPr/@descr")
    if inner and not ignore_images:
        [description] = descriptions
        assert "Row 16" in description and "Austin" not in description
    else:
        assert not descriptions


@pytest.mark.parametrize("end", [225, 245])
def test_chart_must_not_consume_unrelated_or_crossing_rule(end):
    with fitz.open(stream=report(), filetype="pdf") as pdf:
        pdf[0].draw_line((215, 50), (end, 50))
        data = pdf.tobytes()
    out = BytesIO()
    with Converter(stream=data) as cv:
        cv.convert(out)
    assert not Document(out).element.body.xpath(".//wp:docPr/@descr")
