"""Table continuations are opt-in and refer back to original PDF page coordinates."""

import csv
import json
import subprocess
import sys

import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.main import PDF2DOCX

HEADER = ["Station", "Count"]
NORTH = ["North", "17"]
EAST = ["East", "21"]
WEST = ["West", "13"]
SOUTH = ["South", "12"]


def draw(page, rows, top, *, middle=211, height=40):
    edges = 32, middle, 328
    for x in edges:
        page.draw_line((x, top), (x, top + height * len(rows)))
    for i in range(len(rows) + 1):
        y = top + i * height
        page.draw_line((edges[0], y), (edges[-1], y))
    for i, row in enumerate(rows):
        for x, text in zip(edges, row):
            page.insert_text((x + 6, top + i * height + 23), text,
                             fontsize=11, fontname="hebo" if row == HEADER else "helv")


def split_report(*, repeated=False, blank=False, third=False, top=34, middle=211,
                 caption=None, end=366, height=400, tail=False):
    with fitz.open() as pdf:
        page = pdf.new_page(width=360, height=400)
        page.insert_text((32, end - 132), "Table 1. Totals", fontsize=14)
        draw(page, [HEADER, NORTH, EAST], end - 120)
        if tail:
            page.insert_text((32, end + 20), "End of report", fontsize=10)
        if blank:
            pdf.new_page(width=360, height=400)
        page = pdf.new_page(width=360, height=height)
        if caption:
            page.insert_text((32, top - 10), caption, fontsize=12)
        draw(page, ([HEADER] if repeated else []) + [WEST, SOUTH], top, middle=middle,
             height=160 if third else 40)
        if third:
            page = pdf.new_page(width=360, height=400)
            draw(page, [HEADER, ["Coast", "3"]], 30)
        return pdf.tobytes()

ALL_ROWS = [HEADER, NORTH, EAST, WEST, SOUTH]


@pytest.mark.parametrize("recover", [True, False])
def test_cancellation_after_extracting_rows_stops_the_operation(monkeypatch, recover):
    from pdf2docx import ConversionCancelled, Page

    stopped = False
    original = Page.extract_tables

    def extract(page, **settings):
        nonlocal stopped
        result = original(page, **settings)
        stopped = True
        return result

    monkeypatch.setattr(Page, "extract_tables", extract)
    with Converter(stream=split_report()) as pdf:
        with pytest.raises(ConversionCancelled):
            pdf.extract_tables(join_tables=True, ignore_page_error=recover,
                               should_cancel=lambda: stopped)
        assert not pdf.skipped_pages


@pytest.mark.parametrize("repeated", [False, True])
def test_join_retains_source_pages_rows_and_bounds(repeated):
    with Converter(stream=split_report(repeated=repeated)) as pdf:
        before = pdf.extract_tables(include_metadata=True)
        assert len(before) == 2
        assert pdf.extract_tables(join_tables=True) == [ALL_ROWS]
        record, = pdf.extract_tables(join_tables=True, include_metadata=True)
        assert record == {
            **before[0],
            "rows": ALL_ROWS,
            "parts": [
                {"page_index": 0, "bbox": before[0]["bbox"], "row_start": 0,
                 "row_end": 3, "skipped_header": False},
                {"page_index": 1, "bbox": before[1]["bbox"], "row_start": 3,
                 "row_end": 5, "skipped_header": repeated},
            ],
        }
        assert json.loads(json.dumps(record)) == record
        assert pdf.pages[1].extract_tables(extract_stream_table=False) == [before[1]["rows"]]
        assert pdf.extract_tables(include_metadata=True) == before


@pytest.mark.parametrize("options", [
    {"blank": True}, {"end": 281}, {"top": 104}, {"height": 500},
    {"middle": 189}, {"caption": "Table 2. Cost"}, {"tail": True},
])
def test_require_adjacent_pages_aligned_columns_and_no_intervening_content(options):
    with Converter(stream=split_report(**options)) as pdf:
        plain = pdf.extract_tables(include_metadata=True)
        assert len(plain) == 2
        assert pdf.extract_tables(join_tables=True, include_metadata=True) == plain


def test_join_across_three_pages_and_respect_selection():
    with Converter(stream=split_report(third=True)) as pdf:
        result, = pdf.extract_tables(include_metadata=True, join_tables=True)
        assert result["rows"] == ALL_ROWS + [["Coast", "3"]]
        assert [p["row_start"] for p in result["parts"]] == [0, 3, 5]
        assert [p["row_end"] for p in result["parts"]] == [3, 5, 6]
        assert [p["skipped_header"] for p in result["parts"]] == [False, False, True]
        assert pdf.extract_tables(join_tables=True, pages=[0, 2]) == [
            [HEADER, NORTH, EAST], [HEADER, ["Coast", "3"]]]
        assert pdf.extract_tables(join_tables=True, pages=[-1]) == [[HEADER, ["Coast", "3"]]]
        assert pdf.extract_tables(join_tables=True, pages=[]) == []


@pytest.mark.parametrize("label", [NORTH, ["", ""], ["City", "Region"], ["City", "City"]])
def test_identical_data_or_uncertain_labels_are_not_discarded(label):
    with fitz.open() as source:
        for y in (282, 20):
            draw(source.new_page(width=360, height=400), [label, ["Oslo", "East"]], y)
        data = source.tobytes()
    with Converter(stream=data) as pdf:
        result, = pdf.extract_tables(join_tables=True, include_metadata=True)
    assert result["rows"] == [label, ["Oslo", "East"]] * 2
    assert not result["parts"][1]["skipped_header"]


def test_only_the_nearest_tables_join():
    with fitz.open() as source:
        for _ in range(2):
            page = source.new_page(width=360, height=400)
            draw(page, [HEADER, NORTH], 30)
            page.insert_text((32, 231), "Text between different tables.")
            draw(page, [HEADER, EAST], 280)
        data = source.tobytes()
    with Converter(stream=data) as pdf:
        result = pdf.extract_tables(join_tables=True)
    assert result == [[HEADER, NORTH], [HEADER, EAST, NORTH], [HEADER, EAST]]


def test_joined_csv_and_cli(tmp_path):
    source = tmp_path / "report.pdf"
    source.write_bytes(split_report(repeated=True))
    dest = tmp_path / "totals.csv"
    assert PDF2DOCX.table(str(source), join_tables=True) == [ALL_ROWS]
    with Converter(source) as pdf:
        assert pdf.export_tables_csv(dest, join_tables=True) == 1
    assert list(csv.reader(dest.read_text(encoding="utf-8").splitlines())) == ALL_ROWS
    dest.unlink()
    subprocess.run([sys.executable, "-m", "pdf2docx", "table", str(source),
                    "--join_tables=True", f"--csv={dest}"], check=True, timeout=30)
    assert list(csv.reader(dest.read_text(encoding="utf-8").splitlines())) == ALL_ROWS


def test_join_requires_a_boolean_before_extraction(tmp_path):
    dest = tmp_path / "totals.csv"
    with Converter(stream=split_report()) as pdf:
        with pytest.raises(TypeError, match="join_tables"):
            pdf.extract_tables(join_tables=1)
        with pytest.raises(TypeError, match="join_tables"):
            pdf.export_tables_csv(dest, join_tables="yes")
        assert not pdf.pages
    assert not dest.exists()


def test_do_not_mix_tables_with_different_recognized_headers():
    with fitz.open() as source:
        draw(source.new_page(width=360, height=400), [HEADER, NORTH], 282)
        draw(source.new_page(width=360, height=400), [["Category", "Sum"], EAST], 20)
        data = source.tobytes()
    with Converter(stream=data) as pdf:
        assert pdf.extract_tables(join_tables=True) == [[HEADER, NORTH], [["Category", "Sum"], EAST]]


def test_adjust_nested_row_indexes_but_retain_child_page():
    with fitz.open() as source:
        draw(source.new_page(width=360, height=400), [HEADER, NORTH], 282)
        page = source.new_page(width=360, height=400)
        draw(page, [HEADER, ["Season", ""]], 20, height=100)
        for y in (128, 165, 202):
            page.draw_line((222, y), (318, y))
        for x in (222, 270, 318):
            page.draw_line((x, 128), (x, 202))
        for x, y, label in ((228, 150, "Apr"), (276, 150, "10"), (228, 186, "May"), (276, 186, "11")):
            page.insert_text((x, y), label, fontsize=10)
        data = source.tobytes()
    with Converter(stream=data) as pdf:
        result, = pdf.extract_tables(join_tables=True, include_metadata=True)
    child, = result["nested_tables"]
    assert child["row_index"] == 2
    assert child["column_index"] == 1
    assert child["table"]["page_index"] == 1
    assert child["table"]["rows"] == [["Apr", "10"], ["May", "11"]]
    assert result["parts"][1]["skipped_header"]
