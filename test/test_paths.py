"""Tests for filesystem input and output paths."""

from contextlib import closing
import os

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


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
@pytest.mark.parametrize("batched", [False, True])
def test_preserve_private_output(tmp_path, batched):
    output = tmp_path / "report.docx"
    output.write_bytes(b"private")
    output.chmod(0o600)
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((40, 40), "Private")
        with Converter(stream=pdf.tobytes()) as converter:
            convert = converter.convert_batched if batched else converter.convert
            convert(output)
    assert output.stat().st_mode & 0o777 == 0o600
    assert "Private" in [p.text for p in Document(output).paragraphs]
