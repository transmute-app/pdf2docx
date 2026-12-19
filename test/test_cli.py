"""Run commands through the package entry point, including Fire parsing."""

from pathlib import Path
import subprocess
import sys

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
    parse(str(SAMPLE), output, pages=[99])
    assert not output.exists()
    with pytest.raises(IndexError):
        parse(str(SAMPLE), output, pages=[99], raw_exceptions=True)
