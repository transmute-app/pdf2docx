"""Retain both orientations of vertical table headings as editable text."""

from io import BytesIO
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.common.Collection import Collection
from pdf2docx.text.Line import Line


def sales(rotation, drift=0):
    with fitz.open() as pdf:
        page = pdf.new_page(width=300, height=320)
        for x in (20, 120, 220):
            page.draw_line((x, 30), (x, 215))
        for y in (30, 165, 215):
            page.draw_line((20, y), (220, y))
        for x, label in ((45, "North"), (145, "South")):
            origin = fitz.Point(x, 44 if rotation == 270 else 145)
            page.insert_text(origin, label, rotate=rotation, morph=(origin, fitz.Matrix(drift)))
            page.insert_text((x, 194), label + " sales")
        return pdf.tobytes()


@pytest.mark.parametrize("rotation, direction", [(270, "tbRl"), (90, "btLr")])
@pytest.mark.parametrize("mode", ["regular", "restored", "batched"])
@pytest.mark.parametrize("drift", [0, -0.042])
def test_vertical_header_cells_are_editable(tmp_path, rotation, direction, mode, drift):
    data = sales(rotation, drift)
    out = tmp_path / "headings.docx"
    with Converter(stream=data) as converter:
        if mode == "regular":
            converter.convert(out)
        elif mode == "restored":
            converter.parse()
            with Converter(stream=data) as restored:
                restored.restore(converter.store())
                restored.make_docx(out)
        else:
            converter.convert_batched(out, batch_size=1)
        assert converter.extract_tables() == [
            [["North", "South"], ["North sales", "South sales"]]
        ]
    doc = Document(out)
    assert doc.element.body.xpath(".//w:textDirection/@w:val") == [direction, direction]
    assert [cell.text for cell in doc.tables[0].rows[0].cells] == ["North", "South"]


@pytest.mark.parametrize("direction, expected", [(1, "AB"), (-1, "BA")])
def test_vertical_fragments_follow_their_baseline(direction, expected):
    parts = Collection([
        Line({"dir": (0, direction), "spans": [{"text": label, "bbox": (30, y, 40, y + 20)}]})
        for y, label in [(35, "B"), (10, "A")]
    ])
    parts.sort_in_line_order()
    assert "".join(line.text for line in parts) == expected


def test_language_headers_survive_a_dense_research_table():
    source = Path(__file__).parent / "samples" / "demo-whisper_2_3.pdf"
    stream = BytesIO()
    with Converter(source) as pdf:
        pdf.convert(stream, pages=[21])
    root = Document(stream).element.body
    labels = [n.text for n in root.iter(qn("w:t"))]
    assert labels.count("LibriSpeech.test-clean") == 2
    assert labels.count("LibriSpeech.test-other") == 2
    assert len(root.xpath('.//w:textDirection[@w:val="tbRl"]')) >= 20
