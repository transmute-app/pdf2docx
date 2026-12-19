"""Reading order and ruled headers from scaled-down upstream reports."""

from io import BytesIO
import re

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter


def numbered_paragraphs():
    # As in upstream #348, each paragraph number is painted AFTER the text,
    # in a larger font and on the same baseline, in a separate PDF text run.
    with fitz.open() as pdf:
        page = pdf.new_page()
        for i in range(18):
            baseline = 72 + 35 * i
            page.insert_text((64, baseline), f"The text of numbered paragraph {i}.", fontsize=9)
            page.insert_text((9, baseline), f"[{24 + i:04d}]", fontsize=11)
            page.insert_text((64, baseline + 14), "This sentence continues below.", fontsize=9)
        return pdf.tobytes()


@pytest.mark.parametrize("sort", [False, True])
def test_paragraph_numbers_precede_the_text(sort):
    out = BytesIO()
    with Converter(stream=numbered_paragraphs()) as pdf:
        pdf.convert(out, sort=sort)
    document = Document(out)
    assert not document.tables
    text = "\n".join(p.text for p in document.paragraphs)
    pairs = re.findall(r"\[(\d{4})\]\s*The text of numbered paragraph (\d+)\.", text)
    assert pairs == [(f"{24 + i:04d}", str(i)) for i in range(18)]


def budget_table():
    # Upstream #197 has an 11-column table with a tall, wrapped header
    # and just one body row. Its borders consist of short abutting fills.
    with fitz.open() as pdf:
        page = pdf.new_page(width=600, height=600)
        page.insert_text((251, 80), "Budget report", fontsize=18)
        page.insert_text((492, 106), "Unit: USD", fontsize=9)
        grid = [46 + 46 * i for i in range(12)]
        rows = (110, 205, 252)
        for x in grid:
            for top, bottom in zip(rows, rows[1:]):
                page.draw_rect((x, top, x + 0.5, bottom), fill=(0, 0, 0), color=None)
        for y in rows:
            for left, right in zip(grid, grid[1:]):
                for start, stop in ((left, left + 1), (left + 1, right)):
                    page.draw_rect((start, y, stop, y + 0.5), fill=(0, 0, 0), color=None)
        for i, x in enumerate(grid[:-1]):
            page.insert_text((x + 4, 147), "Account", fontsize=8)
            page.insert_text((x + 4, 159), f"No. {i}", fontsize=8)
        page.insert_text((grid[0] + 4, 230), "Total", fontsize=8)
        page.insert_text((grid[1] + 4, 230), "125.00", fontsize=8)
        return pdf.tobytes()


def test_lone_data_row_keeps_all_eleven_headers():
    with Converter(stream=budget_table()) as pdf:
        table, = pdf.extract_tables()
    header, row = table
    assert [" ".join(cell.split()) for cell in header] == [f"Account No. {i}" for i in range(11)]
    assert row == ["Total", "125.00", *([""] * 9)]
