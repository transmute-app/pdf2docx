"""Text painted into blank spaces belongs between the original labels."""

from io import BytesIO
from pathlib import Path

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.layout.Blocks import Blocks
from pdf2docx.text.Line import Line


SAMPLES = Path(__file__).parent / "samples"


def form(rotation, reverse):
    with fitz.open() as pdf:
        page = pdf.new_page()
        fields = [
            (50, "Name:" + " " * 34 + "Date:" + " " * 28 + "End", 12, "helv"),
            (105, "Ada Lovelace", 10, "hebo"),
            (240, "2026", 10, "hebo"),
        ]
        for x, value, size, font in reversed(fields) if reverse else fields:
            page.insert_text((x, 100), value, fontsize=size, fontname=font,
                             color=(0, 0, 1) if font == "hebo" else (0, 0, 0))
        page.set_rotation(rotation)
        return pdf.tobytes()


@pytest.mark.parametrize("rotation", [0, 90, 270])
@pytest.mark.parametrize("mode", ["regular", "restored", "batched"])
def test_values_keep_reading_order_and_style(rotation, mode):
    out = BytesIO()
    with Converter(stream=form(rotation, reverse=mode == "restored")) as cv:
        if mode == "restored":
            cv.parse()
            cv.restore(cv.store())
            cv.make_docx(out)
        elif mode == "batched":
            cv.convert_batched(out)
        else:
            cv.convert(out)
    body = Document(out).element.body
    assert "".join(body.xpath(".//w:t/text()")).split() == ["Name:", "Ada", "Lovelace", "Date:", "2026", "End"]
    assert body.xpath(".//w:r[w:t='Ada Lovelace']/w:rPr/w:color/@w:val") == ["0000FF"]


@pytest.mark.parametrize("name, expected, duplicate", [
    ("demo-table-lattice.pdf", "2020年10月02日", "发票发发票代码"),
    ("demo-text-unnamed-fonts.pdf", "보험료납입기간", "보험료험료"),
])
def test_dates_and_overprinted_substrings(name, expected, duplicate):
    out = BytesIO()
    with Converter(SAMPLES / name) as cv:
        cv.convert(out)
    result = "".join("".join(Document(out).element.body.xpath(".//w:t/text()")).split())
    assert expected in result
    assert duplicate not in result


def test_overlap_chain_does_not_delete_disjoint_ends():
    # The middle run straddles two boxes. The ends do not share ink.
    lines = [Line({"spans": [{"text": text, "bbox": (x, 10, x + 20, 20)}]})
             for x, text in [(0, "left"), (10, "middle"), (20, "right")]]
    blocks = Blocks(lines)
    blocks._remove_overlapped_lines(0.5)
    assert [line.text for line in blocks if line] == ["left", "middle", "right"]
