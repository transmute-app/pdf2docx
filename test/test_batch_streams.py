"""Batched output should leave the caller in charge of the stream."""

from io import BytesIO, StringIO
from pathlib import Path
import tempfile
from zipfile import ZipFile

from docx import Document
from docx.document import Document as WordDocument
import pymupdf as fitz
import pytest

from pdf2docx import Converter, ConversionCancelled


@pytest.fixture
def report(tmp_path, monkeypatch):
    # Make unexpected leftovers visible, including on interruption.
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    with fitz.open() as pdf:
        image = fitz.Pixmap(fitz.csRGB, (0, 0, 24, 24), False)
        image.clear_with(128)
        for i in range(3):
            page = pdf.new_page(width=290, height=300)
            page.insert_text((30, 80), f"Section {i + 1}")
            page.insert_image((36, 128, 70, 162), pixmap=image)
        return pdf.tobytes()


def check_docx(data):
    with ZipFile(data) as package:
        assert package.testzip() is None
        assert len([key for key in package.namelist() if key.startswith("word/media/")]) == 1
    doc = Document(data)
    assert len(doc.sections) == 2
    assert [p.text for p in doc.paragraphs if p.text] == ["Section 1", "Section 3"]
    assert len(doc.inline_shapes) == 2


def test_batch_to_memory_at_current_position(report, tmp_path):
    output = BytesIO(b"prefix")
    output.seek(6)
    events = []

    def progress(done, total):
        assert output.getvalue() == b"prefix"
        events.append((done, total))

    with Converter(stream=report) as cv:
        cv.convert_batched(output, batch_size=1, pages=[2, 0], on_progress=progress)
        assert not cv.pages
    assert not output.closed and output.tell() == len(output.getvalue())
    assert output.getvalue().startswith(b"prefixPK")
    check_docx(BytesIO(output.getvalue()[6:]))
    assert events == [(1, 2), (2, 2)]
    assert not list(tmp_path.iterdir())


def test_spooled_stream_remains_in_memory(report, tmp_path):
    with tempfile.SpooledTemporaryFile(max_size=2**20) as output:
        with Converter(stream=report) as cv:
            cv.convert_batched(output, pages=[0, 2])
        assert output.name is None
        output.seek(0)
        # Python 3.10's spooled file lacks the seekable() used by zipfile.
        check_docx(BytesIO(output.read()))
    assert not list(tmp_path.iterdir())


class PartialWriter:
    def __init__(self):
        self.data = bytearray()
        self.calls = 0

    def write(self, data):
        self.calls += 1
        accepted = min(113, len(data))
        self.data.extend(data[:accepted])
        return accepted


def test_short_writes_without_seek_or_tell(report):
    sink = PartialWriter()
    with Converter(stream=report) as cv:
        cv.convert_batched(sink, pages=[0, 2])
    assert sink.calls > 1
    check_docx(BytesIO(sink.data))


@pytest.mark.parametrize("invalid", [None, 0, -1, True, 2**24, "length"])
def test_no_progress_or_invalid_result_is_an_error(report, tmp_path, invalid):
    class Writer:
        def write(self, data):
            return invalid

    with Converter(stream=report) as cv:
        with pytest.raises(OSError, match="DOCX output stream"):
            cv.convert_batched(Writer(), pages=[0])
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("invalid", [None, StringIO(), 0, object()])
def test_reject_missing_and_text_outputs_before_conversion(report, invalid):
    with Converter(stream=report) as cv:
        with pytest.raises(TypeError, match="binary stream"):
            cv.convert_batched(invalid, on_progress=lambda *_: pytest.fail("Unexpected conversion"))


def test_protect_source_and_reject_readonly_streams(report, tmp_path):
    source = tmp_path / "source.pdf"
    source.write_bytes(report)
    with Converter(source) as cv:
        with source.open("r+b") as output, pytest.raises(ValueError, match="source PDF"):
            cv.convert_batched(output)
        with source.open("rb") as output, pytest.raises(ValueError, match="not writable"):
            cv.convert_batched(output)
    assert source.read_bytes() == report


@pytest.mark.parametrize("mode", ["cancel", "save", "progress"])
def test_interruption_before_stream_copy_changes_nothing(report, tmp_path, monkeypatch, mode):
    output = BytesIO(b"existing")
    saved = False
    original = WordDocument.save

    def save(self, path):
        nonlocal saved
        if mode == "save":
            Path(path).write_bytes(b"partial package")
            raise OSError("disk full")
        original(self, path)
        saved = True

    def progress(done, total):
        if mode == "progress":
            raise ValueError("stop")

    monkeypatch.setattr(WordDocument, "save", save)
    expected = {"cancel": ConversionCancelled, "save": OSError, "progress": ValueError}
    with Converter(stream=report) as cv:
        with pytest.raises(expected[mode]):
            cv.convert_batched(output, batch_size=1, on_progress=progress, should_cancel=lambda: saved)
    assert output.getvalue() == b"existing" and output.tell() == 0
    assert not list(tmp_path.iterdir())


def test_write_error_cleans_up_the_package(report, tmp_path):
    class BrokenSink(PartialWriter):
        def write(self, data):
            if self.calls:
                raise OSError("disconnected")
            return super().write(data)

    sink = BrokenSink()
    with Converter(stream=report) as cv, pytest.raises(OSError, match="disconnected"):
        cv.convert_batched(sink)
    assert len(sink.data) == 113
    assert not list(tmp_path.iterdir())


def test_batch_path_resolved_before_callback_changes_directory(report, tmp_path, monkeypatch):
    destination = tmp_path / "reports"
    destination.mkdir()
    monkeypatch.chdir(destination)
    with Converter(stream=report) as cv:
        cv.convert_batched("chapter.docx", batch_size=1, pages=[0, 2],
                           on_progress=lambda *_: monkeypatch.chdir(tmp_path))
    assert not (tmp_path / "chapter.docx").exists()
    check_docx(destination / "chapter.docx")


def test_large_package_copied_in_bounded_chunks(tmp_path):
    from pdf2docx.common.docx import save_staged_docx

    data = bytes(range(256)) * 3073

    class Package:
        def save(self, path):
            Path(path).write_bytes(data)

    class Stream(BytesIO):
        def write(self, chunk):
            assert len(chunk) <= 256 * 1024
            return super().write(chunk)

    stream = Stream()
    save_staged_docx(Package(), stream, tmp_path)
    assert stream.getvalue() == data
