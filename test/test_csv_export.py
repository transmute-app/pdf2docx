"""CSV export is opt-in and keeps the existing nested-list API intact."""

import csv
import os
import subprocess
import sys

import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.main import PDF2DOCX
from pdf2docx.table.csv_export import write_tables_csv


@pytest.fixture
def report(tmp_path):
    source = tmp_path / "quarterly.pdf"
    with fitz.open() as pdf:
        for quarter in ("April", "June"):
            page = pdf.new_page(width=310, height=210)
            for x in (30, 155, 280):
                page.draw_line((x, 40), (x, 120))
            for y in (40, 80, 120):
                page.draw_line((30, y), (280, y))
            page.insert_text((38, 63), "Month")
            page.insert_text((162, 63), "Change")
            page.insert_text((38, 101), quarter)
            page.insert_text((162, 101), "-37")
        pdf.save(source)
    return source


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.reader(stream))


def test_csv_of_multiple_tables(report, tmp_path):
    out = tmp_path / "summary.csv"
    with Converter(report) as pdf:
        tables = pdf.extract_tables()
        assert not out.exists()
        assert pdf.export_tables_csv(out) == 2
    assert read(out) == tables[0] + [[]] + tables[1]
    assert read(out)[-1] == ["June", "-37"]


def test_empty_selection_writes_an_empty_file(report, tmp_path):
    out = tmp_path / "empty.csv"
    with Converter(stream=report.read_bytes()) as pdf:
        assert pdf.export_tables_csv(str(out), pages=[]) == 0
    assert out.read_bytes() == b""


def test_quoted_cells_and_merged_values(tmp_path):
    out = tmp_path / "quoted.csv"
    row = ['café, "quoted"', "東京\n中文", "carriage\rreturn", "", "1;2", None]
    write_tables_csv([[row]], out)
    assert read(out) == [row[:-1] + [""]]
    assert out.read_bytes().endswith(b"\r\n")
    assert row[-1] is None


@pytest.mark.parametrize("prefix", ["=", "+", "-", "@", "  =", "\t@", "\r+", "\n-", "\ufeff＝", "\u200b＋", "＠", "－"])
def test_formula_like_cells_are_text_in_csv_only(prefix, tmp_path):
    out = tmp_path / "totals.csv"
    value = prefix + "SUM(A1:A3)"
    numbers = ["-0.25", "+73", "-1.0e+4", "-.5", "12", "a=b"]
    original = [[value, *numbers]]
    write_tables_csv([original], out)
    assert read(out) == [["'" + value, *numbers]]
    assert original[0][0] == value


@pytest.mark.parametrize("alias", [False, True])
def test_pdf_cannot_be_replaced(report, tmp_path, alias):
    out = tmp_path / "link.csv" if alias else report
    if alias:
        os.link(report, out)
    original = report.read_bytes()
    with Converter(report) as pdf:
        with pytest.raises(ValueError, match="differ"):
            pdf.export_tables_csv(out)
    assert report.read_bytes() == original


def test_existing_destination_survives_write_failure(tmp_path):
    def broken_rows():
        yield ["row"]
        raise OSError("disk full")

    out = tmp_path / "prior.csv"
    out.write_bytes(b"existing")
    with pytest.raises(OSError, match="disk full"):
        write_tables_csv([broken_rows()], out)
    assert list(tmp_path.iterdir()) == [out]
    assert out.read_bytes() == b"existing"


@pytest.mark.skipif(os.name != "posix", reason="POSIX mode bits")
def test_replacing_existing_csv_keeps_permissions(tmp_path):
    out = tmp_path / "restricted.csv"
    out.touch(mode=0o600)
    write_tables_csv([[["result"]]], out)
    assert out.stat().st_mode & 0o777 == 0o600


def test_table_command_writes_requested_pages_without_printing_data(report, tmp_path):
    out = tmp_path / "June report.csv"
    result = subprocess.run(
        [sys.executable, "-c", "from pdf2docx.main import main; main()", "table",
         report, f"--csv={out}", "--pages=2", "--zero_based_index=False"],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert not result.stdout
    assert read(out) == [["Month", "Change"], ["June", "-37"]]
    assert "Wrote 1 table" in result.stderr
    assert isinstance(PDF2DOCX.table(report, pages=[0]), list)
    assert not report.with_suffix(".docx").exists()


def test_table_command_with_negative_selection_does_not_print_rows(report, tmp_path, capsys):
    destination = tmp_path / "first.csv"
    assert PDF2DOCX.table(report, csv=destination, pages=-2) is None
    assert read(destination) == [["Month", "Change"], ["April", "-37"]]
    assert capsys.readouterr().out == ""


def test_command_requires_explicit_output_path(report):
    with pytest.raises(ValueError, match="output path"):
        PDF2DOCX.table(report, csv=True)
