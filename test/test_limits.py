"""Cooperative cancellation, worker deadlines and staged output protection."""

from io import BytesIO
import multiprocessing
import os
from pathlib import Path
from threading import Event
import time

from docx import Document
from docx.document import Document as WordDocument
import pymupdf as fitz
import pytest

from pdf2docx import Converter, ConversionCancelled, ConversionException, errors, workers


@pytest.fixture
def report():
    with fitz.open() as pdf:
        for index in range(3):
            pdf.new_page().insert_text((45, 55), f"Report {index}")
        return pdf.tobytes()


@pytest.mark.parametrize("timeout, error", [
    (False, TypeError), ("10", TypeError), (-2, ValueError), (0, ValueError),
    (float("nan"), ValueError), (float("inf"), ValueError),
])
def test_bad_timeout_never_writes(report, tmp_path, timeout, error):
    with Converter(stream=report) as pdf:
        with pytest.raises(error, match="timeout"):
            pdf.convert(tmp_path / "example.docx", timeout=timeout)
    assert not list(tmp_path.iterdir())


def test_reject_non_callable_cancellation(report):
    with Converter(stream=report) as pdf, pytest.raises(TypeError, match="should_cancel"):
        pdf.convert(BytesIO(), should_cancel=True)


@pytest.mark.parametrize("method", ["convert", "convert_batched", "extract_tables", "export_tables_csv"])
def test_cancel_before_parsing_and_reuse(method, report, tmp_path):
    out = tmp_path / "output"
    out.write_bytes(b"previous")
    with Converter(stream=report) as pdf:
        args = [] if method == "extract_tables" else [out]
        with pytest.raises(ConversionCancelled, match="cancelled") as error:
            getattr(pdf, method)(*args, should_cancel=lambda: True, ignore_page_error=True)
        assert isinstance(error.value, ConversionException)
        assert pdf.skipped_pages == ()
        assert not pdf.pages
        pdf.convert(BytesIO(), timeout=60, should_cancel=lambda: False)
        assert len(pdf.pages) == 3
    assert out.read_bytes() == b"previous"


@pytest.mark.parametrize("method", ["convert", "convert_batched"])
@pytest.mark.parametrize("after", [1, 3])
def test_stop_between_pages_or_before_save(report, tmp_path, method, after):
    out = tmp_path / "existing.docx"
    out.write_bytes(b"previous")
    stop = Event()
    seen = []

    def progress(done, total):
        seen.append((done, total))
        if done == after:
            stop.set()

    with Converter(stream=report) as pdf:
        with pytest.raises(ConversionCancelled):
            getattr(pdf, method)(out, on_progress=progress, should_cancel=stop.is_set)
    assert seen == [(i, 3) for i in range(1, after + 1)]
    assert out.read_bytes() == b"previous"
    assert list(tmp_path.iterdir()) == [out]


@pytest.mark.parametrize("method", ["convert", "convert_batched"])
def test_deadline_expiring_while_staging(report, tmp_path, monkeypatch, method):
    now = 100
    save = WordDocument.save

    def slow_save(self, path):
        nonlocal now
        save(self, path)
        assert Path(path).is_file()
        now += 11

    monkeypatch.setattr(errors, "monotonic", lambda: now)
    monkeypatch.setattr(WordDocument, "save", slow_save)
    output = tmp_path / "existing.docx"
    output.write_bytes(b"previous")
    with Converter(stream=report) as pdf, pytest.raises(TimeoutError, match="timed out"):
        getattr(pdf, method)(output, timeout=10)
    assert output.read_bytes() == b"previous"
    assert list(tmp_path.iterdir()) == [output]


def test_cancel_staged_csv(report, tmp_path):
    output = tmp_path / "existing.csv"
    output.write_bytes(b"previous")

    def staged():
        return any(tmp_path.glob("*/tables.csv"))

    with Converter(stream=report) as pdf, pytest.raises(ConversionCancelled):
        pdf.export_tables_csv(output, should_cancel=staged)
    assert output.read_bytes() == b"previous"
    assert list(tmp_path.iterdir()) == [output]


def test_callback_error_escapes_recovery_mode(report):
    def stop():
        raise LookupError("shutdown")

    output = BytesIO(b"previous")
    with Converter(stream=report) as pdf, pytest.raises(LookupError, match="shutdown"):
        pdf.convert(output, ignore_page_error=True, should_cancel=stop)
    assert output.getvalue() == b"previous"


def test_slow_worker_is_stopped_at_deadline():
    before = set(multiprocessing.active_children())
    start = time.monotonic()
    with pytest.raises(TimeoutError), errors.conversion_limits(0.25, None):
        workers._run_workers([(time.sleep, (30,))])
    assert time.monotonic() - start < 20
    assert set(multiprocessing.active_children()) == before


def test_cancel_worker_from_parent_after_launch(report, tmp_path):
    before = set(multiprocessing.active_children())
    owner = os.getpid()
    output = tmp_path / "existing.docx"
    output.write_bytes(b"previous")

    def cancel():
        assert os.getpid() == owner
        return bool(set(multiprocessing.active_children()) - before)

    with Converter(stream=report) as pdf, pytest.raises(ConversionCancelled):
        pdf.convert(output, multi_processing=True, cpu_count=1, should_cancel=cancel)
    assert set(multiprocessing.active_children()) == before
    assert output.read_bytes() == b"previous"


def test_no_deadline_by_default_and_nested_callbacks(report):
    stop = Event()
    with errors.conversion_limits(None, stop.is_set):
        assert errors.wait_timeout() == 0.1
        stop.set()
        out = BytesIO()
        with Converter(stream=report) as pdf:
            pdf.convert(out)
        assert Document(out).paragraphs
        with pytest.raises(ConversionCancelled):
            errors.checkpoint()
    assert errors.wait_timeout() is None


@pytest.mark.parametrize("limit", ["deadline", "cancel", "failure"])
def test_worker_wait_for_traceback_observes_limits(monkeypatch, limit):
    # The exception arrived, but the worker stalled before sending its
    # traceback. Fail immediately if the parent attempts a blocking recv.
    now = 0.0
    monkeypatch.setattr(errors, "monotonic", lambda: now)

    class Stalled:
        first = True

        def recv(self):
            assert self.first, "Blocking receive for an unavailable traceback"
            self.first = False
            return ValueError("unreadable page")

        def poll(self, timeout):
            nonlocal now
            assert 0 < timeout <= 0.1
            now += timeout
            return False

    def cancel():
        if limit == "failure" and now:
            raise OSError("cancellation hook failed")
        return limit == "cancel" and now >= 0.2

    error, text = {
        "deadline": (TimeoutError, "timed out"),
        "cancel": (ConversionCancelled, "cancelled"),
        "failure": (OSError, "cancellation hook failed"),
    }[limit]
    with pytest.raises(error, match=text), errors.conversion_limits(0.25, cancel):
        workers._check_result(Stalled(), 2)


def test_worker_exit_between_error_and_traceback():
    reader, writer = multiprocessing.Pipe(duplex=False)
    with writer:
        writer.send(ValueError("unreadable page"))
    with reader, pytest.raises(ConversionException, match="worker 12 exited"):
        workers._check_result(reader, 12)
