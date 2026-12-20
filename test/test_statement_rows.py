"""Keep short statement headings between aligned columns of amounts."""

import csv
from io import BytesIO

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter


DATA = [
    ("", "2025", "2024"),
    ("", "USD'000", "USD'000"),
    ("Revenue", "", ""),
    ("North", "1,230", "973"),
    ("South", "832", "1,054"),
    ("Expenses", "", ""),
    ("Transport", "(124)", "(91)"),
    ("Staff", "(311)", "(307)"),
]


def statement(*, rows=DATA, shift=0, after=0, marker=0, size=11, restart=None, shaded=False):
    with fitz.open() as pdf:
        page = pdf.new_page(width=430, height=420)
        for i, row in enumerate(rows):
            y = 82 + 18 * i + (after if i >= 6 else 0)
            if restart is not None and i >= restart:
                y += 32
            if shaded and i in (2, 5):
                page.draw_rect((35, y - 13, 398, y + 4), color=None, fill=(0.9, 0.9, 0.9))
            for j, content in enumerate(row):
                if not content:
                    continue
                font = "hebo" if i in (0, 2, 5) else "helv"
                points = size if i == 5 else 11
                x = 40 + (marker if i == 5 else 0)
                if j:
                    right = (290 if j == 1 else 390) + (shift if i >= 6 else 0)
                    x = right - fitz.get_text_length(content, fontname=font, fontsize=points)
                page.insert_text((x, y), content, fontname=font, fontsize=points)
        return pdf.tobytes()


EXPECTED = [list(row) for row in DATA]


@pytest.mark.parametrize("shaded", [False, True])
def test_keep_empty_cells_in_section_rows(shaded, tmp_path):
    data = statement(shaded=shaded)
    out = tmp_path / "amounts.csv"
    with Converter(stream=data) as cv:
        assert cv.extract_tables() == []
        assert cv.extract_tables(extract_stream_table=True) == [EXPECTED]
        assert cv.export_tables_csv(out, extract_stream_table=True) == 1
        tables = cv.pages[0].extract_tables(include_metadata=True, extract_stream_table=True)
        assert [t["rows"] for t in tables] == [EXPECTED]
        assert tables[0]["kind"] == "stream"
        layout = cv.store()
    with out.open(encoding="utf-8", newline="") as stream:
        assert list(csv.reader(stream)) == EXPECTED
    with Converter(stream=data) as cv:
        cv.restore(layout)
        assert cv.pages[0].extract_tables(include_metadata=True, extract_stream_table=True) == tables


@pytest.mark.parametrize("only", [False, True])
@pytest.mark.parametrize("shaded", [False, True])
def test_section_label_in_word_table(only, shaded):
    out = BytesIO()
    with Converter(stream=statement(shaded=shaded)) as cv:
        cv.convert(out, tables_only=only, extract_stream_table=True)
    doc = Document(out)
    assert len(doc.tables) == 1
    assert [[cell.text for cell in row.cells] for row in doc.tables[0].rows] == EXPECTED
    assert not "".join(p.text.strip() for p in doc.paragraphs)


def test_separate_year_and_currency_headers_after_a_smaller_gap():
    data = statement(rows=DATA * 2, restart=len(DATA))
    with Converter(stream=data) as cv:
        assert cv.extract_tables(extract_stream_table=True) == [EXPECTED, EXPECTED]


def test_amounts_and_placeholders_share_a_section():
    rows = DATA[:6] + [("Transport", "-", "-"), DATA[-1]]
    with Converter(stream=statement(rows=rows)) as cv:
        assert cv.extract_tables(extract_stream_table=True) == [[list(r) for r in rows]]


@pytest.mark.parametrize("options", [
    {"shift": 20},
    {"after": 28},
    {"marker": 32},
    {"rows": DATA[:5] + [("A normal sentence.", "", "")] + DATA[6:]},
    {"rows": DATA[:5] + [("· List item", "", "")] + DATA[6:]},
    {"rows": DATA[:5] + [("124", "", "")] + DATA[6:]},
    {"rows": DATA[:6] + [("Transport", "Pending", "203")] + DATA[7:]},
    {"rows": DATA[:4] + [("South", "-", "-"), DATA[5], ("Transport", "-", "-"), DATA[7]]},
])
def test_keep_unrelated_labels_outside_the_table(options):
    with Converter(stream=statement(**options)) as cv:
        tables = cv.extract_tables(extract_stream_table=True)
        assert [len(rows) for rows in tables] == [5, 2]
        assert tables[0][2] == ["Revenue", "", ""]
        assert tables[1][-1] == ["Staff", "(311)", "(307)"]


def test_ambiguous_columns_leave_both_tables_untouched():
    # The two labels overlap horizontally with an amount on a different row.
    rows = [("Turnover", "1,230", "973"), ("Gross", "832", "120"),
            ("Expenses", "", ""), ("Staff", "319", "342"),
            ("North", "242", "230"), ("Unusually long description of a departmental balance", "1", "2")]
    with Converter(stream=statement(rows=rows)) as cv:
        tables = cv.extract_tables(extract_stream_table=True)
        assert not any("Expenses" in (cell or "") for t in tables for r in t for cell in r)
