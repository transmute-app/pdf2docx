"""Run desktop batches without importing Tk or requiring a display."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
import time

from docx import Document
import pymupdf
import pytest

from pdf2docx.gui import batch


def make_pdf(folder, text):
    folder.mkdir(exist_ok=True)
    path = folder / "notes.pdf"
    with pymupdf.open() as pdf:
        for name in text:
            pdf.new_page().insert_text((50, 50), name)
        pdf.save(path)
    return path


def read_docx(path):
    return "".join(p.text for p in Document(path).paragraphs)


def test_distinct_files_even_with_the_same_name(tmp_path):
    inputs = [make_pdf(tmp_path / name, [name]) for name in ("First", "Second")]
    existing = tmp_path / "notes.docx"
    existing.write_bytes(b"preserve")
    updates = []
    worker = batch.Batch(inputs, tmp_path)
    deadline = time.monotonic() + 30
    while not worker.poll(updates.append):
        if time.monotonic() >= deadline:
            worker.cancel()
            pytest.fail("Desktop worker did not finish")
        time.sleep(0.01)
    assert worker.reader.closed
    assert existing.read_bytes() == b"preserve"
    outputs = [event.output for event in updates if event.output]
    assert [path.name for path in outputs] == ["notes (2).docx", "notes (3).docx"]
    for path, text in zip(outputs, ("First", "Second")):
        assert read_docx(path) == text
    assert [event.index for event in updates if event.status == "Page 1 of 1"] == [0, 1]


def test_bad_input_does_not_stop_other_jobs(tmp_path):
    missing = tmp_path / "missing.pdf"
    invalid = tmp_path / "invalid.pdf"
    invalid.write_bytes(b"broken")
    inputs = [missing, invalid, make_pdf(tmp_path, ["Good"])]
    updates = []
    batch.convert_files(inputs, tmp_path, Event().is_set, updates.append)
    assert [ev.index for ev in updates if ev.status == "Failed" and ev.detail] == [0, 1]
    assert read_docx(updates[-1].output) == "Good"
    assert {p.name for p in tmp_path.iterdir()} == {"invalid.pdf", "notes.pdf", "notes.docx"}


@pytest.mark.parametrize("when", ["before", "during", "after"])
def test_cancellation_does_not_start_another_file(tmp_path, when):
    cancel = Event()
    files = [make_pdf(tmp_path / name, ["A", "B"]) for name in ("one", "two")]
    updates = []

    def notify(event):
        updates.append(event)
        if (when == "during" and event.status == "Page 1 of 2") or event.output:
            cancel.set()

    if when == "before":
        cancel.set()
    batch.convert_files(files, tmp_path, cancel.is_set, notify)
    assert all(event.index == 0 for event in updates)
    assert list(tmp_path.glob("*.docx")) == ([tmp_path / "notes.docx"] if when == "after" else [])
    if when == "during":
        assert updates[-1].status == "Cancelled"
    if when == "before":
        assert not updates


def test_cancel_after_conversion_before_publish(tmp_path, monkeypatch):
    cancel = Event()
    monkeypatch.setattr(batch.Converter, "convert", lambda *a, **kw: cancel.set())
    updates = []
    batch.convert_files([make_pdf(tmp_path, ["Done"])], tmp_path, cancel.is_set, updates.append)
    assert updates[-1].status == "Cancelled"
    assert [p.name for p in tmp_path.iterdir()] == ["notes.pdf"]


@pytest.mark.parametrize("error", [False, True])
def test_fallback_without_hard_links(tmp_path, monkeypatch, error):
    def unsupported(*args):
        raise OSError("Links unavailable")

    def fail(source, destination):
        destination.write(b"partial")
        raise OSError("Out of space")

    existing = tmp_path / "sample.docx"
    existing.write_bytes(b"original")
    staged = tmp_path / "test.docx"
    staged.write_bytes(b"converted")
    monkeypatch.setattr(batch.os, "link", unsupported)
    target = tmp_path / "sample (2).docx"
    if error:
        monkeypatch.setattr(batch.shutil, "copyfileobj", fail)
        with pytest.raises(OSError, match="Out of space"):
            batch._publish(staged, tmp_path, "sample")
        assert not target.exists()
    else:
        assert batch._publish(staged, tmp_path, "sample") == target
        assert target.read_bytes() == b"converted"
    assert existing.read_bytes() == b"original"


def test_concurrent_writers(tmp_path):
    inputs = [tmp_path / f"input{i}.docx" for i in range(8)]
    for i, path in enumerate(inputs):
        path.write_text(str(i), encoding="utf-8")
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda p: batch._publish(p, tmp_path, "target"), inputs))
    assert len(set(results)) == len(inputs)
    assert [p.read_text(encoding="utf-8") for p in results] == [str(i) for i in range(len(inputs))]


def test_child_failure_does_not_leak_handles(tmp_path, monkeypatch):
    from multiprocessing.process import BaseProcess

    def unavailable(self):
        raise OSError("spawn failed")

    monkeypatch.setattr(BaseProcess, "start", unavailable)
    with pytest.raises(OSError, match="spawn failed"):
        batch.Batch([], tmp_path)


def test_cancel_between_jobs_preserves_results(tmp_path):
    source = make_pdf(tmp_path, ["Keep"])
    updates = []
    worker = batch.Batch([source], tmp_path)
    worker.process.join(30)
    assert not worker.process.is_alive()
    # The UI may be handling a click while the child is exiting.
    worker.cancel()
    worker.cancel()
    assert worker.stopping
    assert worker.poll(updates.append)
    assert read_docx(updates[-1].output) == "Keep"
