"""Regression coverage for list markers mistaken for a borderless table."""

from io import BytesIO

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.common.share import is_list_item
from pdf2docx.text.Line import Line, bullet_row
from pdf2docx.text.Lines import Lines


def convert(marker="\x95", **settings):
    with fitz.open() as pdf:
        page = pdf.new_page()
        for i in range(4):
            y = 80 + 14 * i
            # WinAnsi 0x95 is the Unicode bullet in the base 14 Times font.
            page.insert_text((75, y), marker, fontsize=12, fontname="tiro")
            page.insert_text((93, y), f"Item number {i}", fontsize=12, fontname="tiro")
        output = BytesIO()
        with Converter(stream=pdf.tobytes()) as converter:
            converter.convert(output, **settings)
    return Document(output)


def test_one_editable_paragraph_per_item():
    document = convert()
    assert not document.tables
    assert [p.text for p in document.paragraphs if p.text] == [
        f"•\tItem number {i}" for i in range(4)
    ]


def test_numeric_column_remains_a_table():
    table, = convert("1").tables
    assert table.cell(0, 0).text.split() == ["1"] * 4
    assert table.cell(0, 1).text.startswith("Item number 0")


def test_opt_out_restores_table_detection():
    assert len(convert(list_not_table=False).tables) == 1


def line(text, x, y=80, font="Times"):
    bbox = (x, y, x + 8, y + 14)
    return Line({"spans": [{"text": text, "font": font, "bbox": bbox}]})


def test_private_use_bullet_and_wrapped_continuation():
    lines = Lines([
        line("\uf0b7", 50, font="OpenSymbol"), line("First", 68),
        line("continued", 68, y=93),
        line("\uf0b7", 50, y=106, font="OpenSymbol"), line("Last", 68, y=106),
    ])
    first, last = lines.split_vertically_by_text(0.2, 1.0)
    assert [item.text for item in first] == ["•", "First", "continued"]
    assert first[0].spans[0].font == "Times"
    assert [item.text for item in last] == ["•", "Last"]


@pytest.mark.parametrize("row", [
    [line("•", 50)], [line("•", 50), line("far", 200)],
    [line("•", 50), line("text", 65), line("other", 110)],
    [line("•", 50), line("below", 65, y=110)],
    [line("•", 50), line(" ", 65)], [line("1", 50), line("label", 65)],
])
def test_ambiguous_rows_are_not_lists(row):
    assert not bullet_row(row)


def test_marker_classifier():
    assert is_list_item("▪") == "▪"
    assert is_list_item("\uf0b7") == "•"
    assert is_list_item("123") == "123"
    assert is_list_item("123", numbers=False) is None
    assert is_list_item("+", bullets=[43]) == "+"
    assert is_list_item("•", bullets=False) is None
    assert is_list_item("") is None
    assert is_list_item(["1"]) is None
