"""Supervise PDF workers through completion, including native process exits."""

from io import BytesIO
import multiprocessing
import os
import subprocess
import sys
from zipfile import ZipFile

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter, ConversionException
from pdf2docx import workers


def source(encrypted=False):
    with fitz.open() as pdf:
        for number in range(1, 7):
            pdf.new_page().insert_text((45, 45), f"Résumé {number}")
        if encrypted:
            return pdf.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="demo", owner_pw="owner")
        return pdf.tobytes()


@pytest.mark.parametrize("requested, available, expected", [
    (0, 100, [2, 2, 1, 1, 1, 1, 1, 1]),
    (2, 16, [5, 5]),
    (5, 3, [4, 3, 3]),
    (10, 100, [1] * 10),
    (0, None, [10]),
])
def test_worker_limit_and_balance(monkeypatch, requested, available, expected):
    monkeypatch.setattr(os, "process_cpu_count", lambda: available, raising=False)
    chunks = list(workers._chunks(range(10), requested))
    assert [len(chunk) for chunk in chunks] == expected
    assert [i for chunk in chunks for i in chunk] == list(range(10))
    assert list(workers._chunks([], requested)) == []


@pytest.mark.parametrize("encrypted", [False, True])
def test_stream_workers_match_serial_layout_and_progress(encrypted):
    data = source(encrypted)
    outputs = []
    for parallel in (False, True):
        output = BytesIO()
        reports = []
        with Converter(stream=data, password="demo" if encrypted else None) as converter:
            converter.convert(
                output, pages=iter([-1, 1, 0, 1]), multi_processing=parallel, cpu_count=2,
                on_progress=lambda i, total: reports.append((os.getpid(), i, total)),
            )
            assert [p.id for p in converter.pages if p.finalized] == [0, 1, 5]
            assert converter.store()["page_cnt"] == 6
            assert converter.skipped_pages == ()
        assert reports == [(os.getpid(), i, 3) for i in range(1, 4)]
        assert [p.text for p in Document(output).paragraphs if p.text] == [
            "Résumé 1", "Résumé 2", "Résumé 6",
        ]
        with ZipFile(output) as archive:
            outputs.append(archive.read("word/document.xml"))
    assert outputs[0] == outputs[1]


def test_reuse_clears_previous_pages(tmp_path):
    pdf = tmp_path / "input.pdf"
    pdf.write_bytes(source())
    with Converter(pdf) as converter:
        converter.convert(BytesIO(), pages=[0, 1, 2])
        converter.convert(BytesIO(), pages=[-1], multi_processing=True)
        assert [p.id for p in converter.pages if p.finalized] == [5]
        with pytest.raises(ConversionException, match="No parsed pages"):
            converter.convert(BytesIO(), pages=[], multi_processing=True)
        assert not converter.pages


def test_invalid_input_fails_before_launch(monkeypatch):
    def fail(*args):
        pytest.fail("unexpected worker launch")

    monkeypatch.setattr(workers, "_run_workers", fail)
    with Converter(stream=source()) as converter:
        with pytest.raises(IndexError, match="out of range"):
            converter.convert(BytesIO(), pages=[6], multi_processing=True)
        with pytest.raises(ValueError, match="Debug"):
            converter.convert(BytesIO(), debug=True, multi_processing=True)
    with Converter(stream=source(True), password="wrong") as converter:
        with pytest.raises(ConversionException, match="password"):
            converter.convert(BytesIO(), multi_processing=True)


def test_worker_exception_preserves_type_and_traceback():
    before = set(multiprocessing.active_children())
    with pytest.raises(ValueError, match="invalid literal") as caught:
        workers._run_workers([(int, ("bad",))])
    assert "ValueError" in str(caught.value.__cause__)
    assert set(multiprocessing.active_children()) == before


def test_unexpected_exit_aborts_other_workers_without_hanging():
    # Run the supervisor itself with a deadline. A regression cannot hang pytest.
    script = """
import multiprocessing, os, time
from pdf2docx import ConversionException
from pdf2docx.workers import _run_workers
if __name__ == "__main__":
    try:
        _run_workers([(time.sleep, (90,)), (os._exit, (23,))])
    except ConversionException as error:
        assert "exited without returning a result" in str(error), str(error)
    else:
        raise AssertionError("lost worker was ignored")
    assert not multiprocessing.active_children()
"""
    subprocess.run([sys.executable, "-c", script], check=True, timeout=35)


def test_failed_worker_cleans_up_private_files(tmp_path, monkeypatch):
    output = tmp_path / "existing.docx"
    output.write_bytes(b"existing")
    directories = []

    def fail(jobs):
        _, args = jobs[0]
        private_source = args[0]
        directories.append(private_source.parent)
        assert private_source.read_bytes() == data
        raise ConversionException("worker error")

    data = source()
    monkeypatch.setattr(workers, "_run_workers", fail)
    with Converter(stream=data) as converter:
        with pytest.raises(ConversionException, match="worker error"):
            converter.convert(output, multi_processing=True)
    assert directories and not directories[0].exists()
    assert output.read_bytes() == b"existing"
