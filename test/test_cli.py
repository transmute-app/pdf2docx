"""Run commands through the package entry point, including Fire parsing."""

from pathlib import Path
import subprocess
import sys

from docx import Document
import pymupdf
import pytest

from pdf2docx import parse


SAMPLE = Path(__file__).parent / "samples" / "demo-text.pdf"


def command(*args):
    return subprocess.run(
        [sys.executable, "-c", "from pdf2docx.main import main; main()", *args],
        capture_output=True, text=True, timeout=60,
    )


@pytest.mark.parametrize("action", ["convert", "table"])
def test_invalid_selection_fails(action, tmp_path):
    output = tmp_path / "unused.docx"
    args = [output] if action == "convert" else []
    result = command(action, SAMPLE, *args, "--pages=99")
    assert result.returncode != 0
    assert "out of range" in result.stderr
    assert not output.exists()


def test_successful_table_query():
    result = command("table", SAMPLE)
    assert result.returncode == 0, result.stderr


def test_parse_error_handling(tmp_path):
    output = tmp_path / "unused.docx"
    with pytest.raises(IndexError, match="out of range"):
        parse(str(SAMPLE), output, pages=[99])
    assert not output.exists()
    with pytest.raises(IndexError):
        parse(str(SAMPLE), output, pages=[99], raw_exceptions=True)


def test_batched_command(tmp_path):
    source = tmp_path / "catalog.pdf"
    with pymupdf.open() as pdf:
        for i in range(1, 5):
            pdf.new_page().insert_text((40, 40), f"Report {i}")
        pdf.save(source)

    result = command("convert", source, "--batch_size=1", "--pages=2,4",
                     "--zero_based_index=False", "--parse_stream_table=False")
    assert result.returncode == 0, result.stderr
    document = Document(source.with_suffix(".docx"))
    assert [p.text for p in document.paragraphs if p.text] == ["Report 2", "Report 4"]


def test_invalid_batch_size_fails(tmp_path):
    output = tmp_path / "unused.docx"
    result = command("convert", SAMPLE, output, "--batch_size=0")
    assert result.returncode != 0
    assert "positive integer" in result.stderr
    assert not output.exists()


def test_parse_propagates_source_errors(tmp_path):
    with pytest.raises(pymupdf.FileNotFoundError):
        parse(tmp_path / "missing.pdf")
    assert not list(tmp_path.iterdir())


def test_parse_positional_selection(tmp_path):
    output = tmp_path / "sample.docx"
    parse(SAMPLE, output, None, 0, 1, raw_exceptions=True)
    assert Document(output).paragraphs


def test_one_based_page_zero_fails(tmp_path):
    output = tmp_path / "unused.docx"
    result = command("convert", SAMPLE, output, "--pages=0", "--zero_based_index=False")
    assert result.returncode != 0
    assert "one-based" in result.stderr
    assert not output.exists()


def test_cli_timeout_preserves_previous_output(tmp_path):
    output = tmp_path / "existing.docx"
    output.write_bytes(b"previous")
    result = command("convert", SAMPLE, output, "--timeout=0.000000001")
    assert result.returncode != 0
    assert "timed out" in result.stderr
    assert output.read_bytes() == b"previous"
