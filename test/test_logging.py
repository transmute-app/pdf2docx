"""A library import must respect its host application's logging setup."""

import logging
from pathlib import Path
import subprocess
import sys

import pymupdf
import pytest

from pdf2docx import Converter

SAMPLE = Path(__file__).parent / "samples" / "demo-text.pdf"


@pytest.mark.parametrize("windowed", [False, True])
def test_no_root_configuration_or_console_dependency(tmp_path, windowed):
    output = tmp_path / "result.docx"
    code = """
import sys, logging
if sys.argv[3] == "True":
    sys.stdout = sys.stderr = None
root = logging.getLogger()
handlers, level = root.handlers[:], root.level
import pdf2docx
assert root.handlers == handlers and root.level == level
with pdf2docx.Converter(sys.argv[1]) as converter:
    converter.convert(sys.argv[2], raw_exceptions=True)
assert root.handlers == handlers and root.level == level
"""
    result = subprocess.run(
        [sys.executable, "-c", code, SAMPLE, output, str(windowed)],
        capture_output=True,
        timeout=45,
    )
    assert result.returncode == 0, result.stderr
    assert not result.stdout
    assert b"Start to convert" not in result.stderr
    assert output.stat().st_size > 0


def test_application_can_collect_logs_without_document_text(caplog, tmp_path):
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        for _ in range(2):
            page.insert_text((30, 50), "Confidential document")
        data = pdf.tobytes()

    with caplog.at_level(logging.INFO, logger="pdf2docx"):
        with Converter(stream=data) as converter:
            converter.convert(tmp_path / "result.docx", raw_exceptions=True)

    assert "Opening document" in caplog.text
    assert "Skipping overlapping line" in caplog.text
    assert "Confidential document" not in caplog.text
    assert all("\x1b" not in record.message for record in caplog.records)
    assert any(record.name == "pdf2docx.converter" for record in caplog.records)


def test_command_line_keeps_progress_on_stderr(tmp_path):
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from pdf2docx.main import main; main()",
            "convert",
            SAMPLE,
            tmp_path / "result.docx",
        ],
        capture_output=True,
        timeout=45,
    )
    assert result.returncode == 0, result.stderr
    assert b"Opening document" in result.stderr
    assert b"Creating pages" in result.stderr
    assert b"Opening document" not in result.stdout
    assert b"\x1b[" not in result.stderr
