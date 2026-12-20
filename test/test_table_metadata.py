"""Optional table titles, coordinates and source page indexes."""

import json
from pathlib import Path

import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.main import PDF2DOCX


SAMPLES = Path(__file__).parent / "samples"


def report(*, label="Budget report", y=90, x=40, size=16, units=False, font="helv"):
    with fitz.open() as pdf:
        pdf.new_page()
        page = pdf.new_page(width=400, height=500)
        if label:
            page.insert_text((x, y), label, fontsize=size, fontname=font)
        if units:
            page.insert_text((290, 110), "Unit: USD", fontsize=9)
        for x in (40, 190, 340):
            page.draw_line((x, 120), (x, 220))
        for y in (120, 170, 220):
            page.draw_line((40, y), (340, y))
        for index, text in enumerate(("Group", "Sum", "North", "347")):
            page.insert_text((50 + 150 * (index % 2), 145 + 50 * (index // 2)), text, fontsize=10)
        return pdf.tobytes()


def test_location_and_title_leave_the_rows_unchanged(tmp_path):
    path = tmp_path / "report.pdf"
    path.write_bytes(report(units=True))
    with Converter(path) as pdf:
        original, = pdf.extract_tables(pages=[1])
        record, = pdf.extract_tables(pages=[-1], include_metadata=True)
        assert record == {
            "title": "Budget report", "page_index": 1, "kind": "lattice",
            "bbox": [40.0, 120.0, 340.0, 220.0], "rows": original, "nested_tables": [],
        }
        assert json.loads(json.dumps(record)) == record
        assert pdf.extract_tables(pages=[0], include_metadata=True) == []
    assert PDF2DOCX.table(path, include_metadata=True) == [record]


@pytest.mark.parametrize("settings, expected", [
    ({"label": "Table 7. Invoices", "size": 10}, "Table 7. Invoices"),
    ({"label": "May:", "size": 10}, "May:"),
    ({"label": "Invoices", "size": 10, "font": "hebo"}, "Invoices"),
    ({"label": "Results", "size": 10, "x": 178}, "Results"),
    ({"label": "Continued from above.", "size": 10}, None),
    ({"label": "Unrelated prose", "size": 10}, None),
    ({"label": "Distant", "y": 35}, None),
    ({"label": None, "units": True}, None),
    ({"label": None}, None),
])
def test_title_is_optional(settings, expected):
    with Converter(stream=report(**settings)) as pdf:
        record, = pdf.extract_tables(include_metadata=True)
        assert record["title"] == expected


def test_section_boundary_titles_survive_serialization():
    path = SAMPLES / "demo-table-nested.pdf"
    with Converter(path) as pdf:
        tables = pdf.extract_tables(include_metadata=True)
        layout = pdf.store()
    assert [t["title"] for t in tables] == ["A table in column one:", "Nested explicit table:"]
    with Converter(path) as pdf:
        pdf.restore(layout)
        assert pdf.pages[0].extract_tables(include_metadata=True) == tables
        assert pdf.pages[0].extract_tables() == [t["rows"] for t in tables]


def test_stream_detection_is_still_opt_in():
    with Converter(SAMPLES / "demo-table.pdf") as pdf:
        regular = pdf.extract_tables(include_metadata=True)
        stream = pdf.extract_tables(extract_stream_table=True, include_metadata=True)
        assert [t for page in pdf.pages for t in page.extract_tables(include_metadata=True)] == regular
        assert [
            t for page in pdf.pages
            for t in page.extract_tables(extract_stream_table=True, include_metadata=True)
        ] == stream
    assert all(t["kind"] == "lattice" for t in regular)
    assert any(t["kind"] == "stream" for t in stream)
    assert [t for t in stream if t["kind"] == "lattice"] == regular


def test_invalid_metadata_setting():
    with Converter(stream=report()) as pdf, pytest.raises(TypeError, match="include_metadata"):
        pdf.extract_tables(include_metadata="yes")


@pytest.mark.parametrize("setting", ["include_metadata", "extract_stream_table"])
def test_invalid_page_setting_on_empty_page(setting):
    with Converter(stream=report()) as pdf:
        pdf.parse(pages=[0])
        with pytest.raises(TypeError, match=setting):
            pdf.pages[0].extract_tables(**{setting: "no"})
