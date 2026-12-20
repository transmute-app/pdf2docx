"""Keep distant captions and footer rows out of borderless tables."""

from io import BytesIO

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter


FIRST = [["Region", "Current", "Previous"], ["North", "143", "120"], ["South", "95", "119"]]
SECOND = [["Period", "Input", "Output"], ["June", "590", "506"], ["July", "723", "636"]]


def report(*, separated=False, footer=False):
    with fitz.open() as pdf:
        page = pdf.new_page(width=420, height=520)
        page.insert_text((36, 40), "Performance overview", fontsize=16)
        for top, rows in [(132, FIRST)] + ([(282, SECOND)] if separated else []):
            for i, row in enumerate(rows):
                for left, text in zip([36, 206, 312], row):
                    page.insert_text((left, top + i * 20), text, fontsize=11)
        if footer:
            page.insert_text((32, 482), "Quarterly report", fontsize=9)
            page.insert_text((380, 482), "79", fontsize=9)
        return pdf.tobytes()


@pytest.mark.parametrize("separated", [True, False])
@pytest.mark.parametrize("footer", [True, False])
def test_first_row_after_a_gap_belongs_to_the_next_table(separated, footer):
    data = report(separated=separated, footer=footer)
    expected = [FIRST, SECOND] if separated else [FIRST]
    with Converter(stream=data) as cv:
        assert cv.extract_tables() == []
        assert cv.extract_tables(extract_stream_table=True) == expected
        assert cv.pages[0].extract_tables(extract_stream_table=True) == expected
        records = cv.pages[0].extract_tables(extract_stream_table=True, include_metadata=True)
        assert [r["rows"] for r in records] == expected
        assert all(r["kind"] == "stream" for r in records)
        layout = cv.store()
    with Converter(stream=data) as cv:
        cv.restore(layout)
        assert cv.pages[0].extract_tables(extract_stream_table=True, include_metadata=True) == records


@pytest.mark.parametrize("only", [True, False])
def test_footer_does_not_become_a_fourth_column_in_word(only):
    out = BytesIO()
    with Converter(stream=report(separated=True, footer=True)) as cv:
        cv.convert(out, tables_only=only, extract_stream_table=True)
    doc = Document(out)
    rows = [[[cell.text for cell in row.cells] for row in table.rows] for table in doc.tables]
    assert rows == [FIRST, SECOND]
    text = "".join(p.text for p in doc.paragraphs)
    for label in ("Quarterly report", "79"):
        assert text.count(label) == (0 if only else 1)
