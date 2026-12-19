"""Tests for filesystem input and output paths."""

from contextlib import closing

from docx import Document
import pymupdf
import pytest

from pdf2docx import Converter


@pytest.mark.parametrize("name", ["report.PDF", "report.v2.pdf", "report"])
def test_default_path(tmp_path, name):
    source = tmp_path / name
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((40, 40), "Report")
        source.write_bytes(pdf.tobytes())

    with closing(Converter(source)) as converter:
        converter.convert(raw_exceptions=True)

    assert source.read_bytes().startswith(b"%PDF")
    assert "Report" in [p.text for p in Document(source.with_suffix(".docx")).paragraphs]
