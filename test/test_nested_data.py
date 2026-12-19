"""Read inner tables without interpreting the outer cell's string representation."""

import json
from pathlib import Path

import pymupdf as fitz

from pdf2docx import Converter
from pdf2docx.table.Cell import Cell


def test_nested_records_match_the_containing_cell():
    path = Path(__file__).parent / "samples" / "demo-table-nested.pdf"
    with Converter(path) as pdf:
        original = pdf.extract_tables()
        first, second = pdf.extract_tables(include_metadata=True)
        assert original == [first["rows"], second["rows"]]
        assert first["nested_tables"] == []
        nested, = second["nested_tables"]
        assert (nested["row_index"], nested["column_index"]) == (1, 1)
        child = nested["table"]
        assert child["page_index"] == second["page_index"]
        assert child["kind"] == "lattice"
        assert child["nested_tables"] == []
        assert fitz.Rect(second["bbox"]).contains(child["bbox"])
        assert [[cell.strip() for cell in row] for row in child["rows"]] == [["5", "5"], ["5", "5"]]
        assert json.loads(json.dumps(second)) == second


def test_recursive_tables_have_independent_coordinates():
    with fitz.open() as pdf:
        page = pdf.new_page()
        for x, y, width, height in ((50, 60, 480, 420), (70, 80, 196, 180), (78, 88, 80, 74)):
            for i in range(3):
                page.draw_line((x + i * width / 2, y), (x + i * width / 2, y + height))
                page.draw_line((x, y + i * height / 2), (x + width, y + i * height / 2))
        page.insert_text((90, 108), "A", fontsize=9)
        page.insert_text((310, 302), "End")
        data = pdf.tobytes()

    with Converter(stream=data) as pdf:
        outer, = pdf.extract_tables(include_metadata=True)
        layout = pdf.store()
    assert outer["rows"][1][1] == "End"
    child = outer["nested_tables"][0]["table"]
    grandchild = child["nested_tables"][0]["table"]
    assert grandchild["rows"] == [["A", ""], ["", ""]]
    assert grandchild["bbox"] == [78.0, 88.0, 158.0, 162.0]
    assert not grandchild["nested_tables"]
    with Converter(stream=data) as pdf:
        pdf.restore(layout)
        assert pdf.pages[0].extract_tables(
            include_metadata=True, extract_stream_table=False
        ) == [outer]


def test_cell_reads_each_descendant_once():
    class Child:
        calls = 0

        @property
        def text(self):
            self.calls += 1
            return [["Revenue", "5"]]

    child = Child()
    assert "Revenue" in Cell()._block_text(child)
    assert child.calls == 1
