"""Read ruled grids inside an automatically inferred layout table."""

import csv
from io import BytesIO

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter

ROWS = [["Place", "Units"], ["North", "17"]]


def with_figure(*, pair=False):
    with fitz.open() as pdf:
        page = pdf.new_page(width=520, height=340)
        page.draw_circle((48, 100), 22, color=None, fill=(1, 0, 0))
        for start in [246, 365] if pair else [246]:
            for x in (start, start + 50, start + 100):
                page.draw_line((x, 76), (x, 164))
            for y in (76, 120, 164):
                page.draw_line((start, y), (start + 100, y))
            for i, row in enumerate(ROWS):
                for j, text in enumerate(row):
                    page.insert_text((start + 6 + j * 50, 100 + i * 44), text, fontsize=11)
        page.insert_text((60, 239), "Additional information")
        return pdf.tobytes()


@pytest.mark.parametrize("pair", [False, True])
@pytest.mark.parametrize("join", [False, True])
def test_extract_grids_inside_excluded_stream_table(pair, join, tmp_path):
    data = with_figure(pair=pair)
    count = 2 if pair else 1
    with Converter(stream=data) as cv:
        display, = cv.extract_tables(extract_stream_table=True, include_metadata=True)
        assert display["kind"] == "stream"
        assert len(display["nested_tables"]) == count
        assert cv.extract_tables(join_tables=join) == [ROWS] * count
        records = cv.extract_tables(include_metadata=True, join_tables=join)
        assert records == [child["table"] for child in display["nested_tables"]]
        assert [record["bbox"][0] for record in records] == [246, 365][:count]
        assert all(record["kind"] == "lattice" and record["title"] is None for record in records)
        layout = cv.store()
        target = tmp_path / "grids.csv"
        assert cv.export_tables_csv(target, join_tables=join) == count
        with target.open(encoding="utf-8", newline="") as stream:
            assert list(csv.reader(stream)) == ROWS + ([[]] + ROWS if pair else [])

    with Converter(stream=data) as cv:
        cv.restore(layout)
        assert cv.pages[0].extract_tables(include_metadata=True) == records


@pytest.mark.parametrize("mode", ["regular", "batched", "restored"])
def test_tables_only_in_word_skips_the_figure(mode, tmp_path):
    data = with_figure(pair=True)
    out = tmp_path / "grids.docx"
    with Converter(stream=data) as cv:
        if mode == "batched":
            cv.convert_batched(out, batch_size=1, tables_only=True)
        elif mode == "restored":
            cv.parse()
            with Converter(stream=data) as restored:
                restored.restore(cv.store())
                restored.make_docx(out, tables_only=True)
                full = BytesIO()
                restored.make_docx(full)
                assert Document(full).element.body.xpath(".//w:drawing")
        else:
            cv.convert(out, tables_only=True)
    doc = Document(out)
    assert len(doc.tables) == 2
    for table in doc.tables:
        assert [[cell.text for cell in row.cells] for row in table.rows] == ROWS
    assert not doc.element.body.xpath(".//w:drawing")
    assert "Additional" not in "".join(doc.element.body.xpath(".//w:t/text()"))
