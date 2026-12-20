"""Reopening a worker input must not select a different revision of the PDF."""

from io import BytesIO
import os

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter, ConversionException, workers


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "paper.pdf"
    with fitz.open() as pdf:
        for title in ("First", "Second"):
            pdf.new_page().insert_text((45, 80), title)
        pdf.save(path)
    return path


def change_timestamp(path):
    info = path.stat()
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns + 10_000_000_000))


@pytest.mark.parametrize("when", ["before", "during"])
def test_detect_edits_before_using_any_results(source, monkeypatch, when):
    destination = source.with_suffix(".docx")
    destination.write_bytes(b"keep")
    launches = []

    def run(jobs):
        launches.append(len(jobs))
        change_timestamp(source)

    monkeypatch.setattr(workers, "_run_workers", run)
    with Converter(source) as cv:
        if when == "before":
            change_timestamp(source)
        with pytest.raises(ConversionException, match="source PDF changed"):
            cv.convert(destination, multi_processing=True, cpu_count=1)
        assert not cv.pages
    assert launches == ([1] if when == "during" else [])
    assert destination.read_bytes() == b"keep"


@pytest.mark.skipif(os.name == "nt", reason="Windows can lock the opened file")
@pytest.mark.parametrize("replace", [False, True])
def test_input_replaced_even_with_matching_size_and_time(source, monkeypatch, replace):
    def fail(jobs):
        pytest.fail("workers cannot use a different file")

    monkeypatch.setattr(workers, "_run_workers", fail)
    with Converter(source) as cv:
        info = source.stat()
        if replace:
            replacement = source.with_name("replacement.pdf")
            replacement.write_bytes(source.read_bytes())
            os.utime(replacement, ns=(info.st_atime_ns, info.st_mtime_ns))
            replacement.replace(source)
        else:
            source.unlink()
        with pytest.raises(ConversionException, match="source PDF changed"):
            cv.convert(BytesIO(), multi_processing=True)


@pytest.mark.parametrize("memory", [False, True])
def test_worker_mode_preserves_live_edits_and_selection(source, monkeypatch, memory):
    def fail(jobs):
        pytest.fail("reopening the unedited input would lose the revision")

    monkeypatch.setattr(workers, "_run_workers", fail)
    kwargs = {"stream": source.read_bytes()} if memory else {"pdf_file": source}
    with Converter(**kwargs) as cv:
        cv.fitz_doc[1].insert_text((45, 145), "Revision")
        for _ in range(2):
            events = []
            out = BytesIO()
            cv.convert(out, pages=iter([-1]), multi_processing=True, cpu_count=1,
                       on_progress=lambda i, count: events.append((i, count)))
            assert events == [(1, 1)]
            assert cv.fitz_doc.is_dirty
            assert cv.store()["page_cnt"] == 2
            assert [p.id for p in cv.pages if p.finalized] == [1]
            text = [p.text for p in Document(out).paragraphs]
            assert "Second" in text and "Revision" in text and "First" not in text
    with fitz.open(source) as pdf:
        assert "Revision" not in pdf[1].get_text()


@pytest.mark.parametrize("change_count", [True, False])
def test_worker_does_not_reopen_original_after_serializing_edits(source, change_count):
    output = BytesIO()
    with Converter(source) as cv:
        page = cv.fitz_doc.new_page() if change_count else cv.fitz_doc[1]
        page.insert_text((45, 145), "Serialized edit")
        # On recent PyMuPDF versions even saving to memory can clear is_dirty.
        cv.fitz_doc.tobytes(garbage=4 if change_count else 0)
        cv.convert(output, pages=[-1], multi_processing=True, cpu_count=1)
        assert cv.store()["page_cnt"] == (3 if change_count else 2)
    assert "Serialized edit" in [p.text for p in Document(output).paragraphs]
