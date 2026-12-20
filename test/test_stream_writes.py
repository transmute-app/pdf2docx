"""Regular and debug exports must fully deliver every part of the ZIP."""

import gc
from io import BytesIO, StringIO
from zipfile import ZipFile

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter, parse


@pytest.fixture
def data():
    with fitz.open() as pdf:
        pdf.new_page().insert_text((36, 120), "Leave my input alone")
        return pdf.tobytes()


class ShortBuffer(BytesIO):
    def write(self, data):
        return super().write(data[:83])


class Pipe:
    def __init__(self):
        self.buffer = ShortBuffer()

    def write(self, data):
        return self.buffer.write(data)

    def getvalue(self):
        return self.buffer.getvalue()


@pytest.mark.parametrize("stream", [ShortBuffer, Pipe])
@pytest.mark.parametrize("mode", ["regular", "debug", "restored", "workers"])
def test_short_writes_complete_a_valid_zip(data, tmp_path, stream, mode):
    target = stream()
    with Converter(stream=data) as cv:
        if mode == "debug":
            cv.debug_page(0, target, tmp_path / "plot.pdf", tmp_path / "layout.json")
        elif mode == "restored":
            cv.parse()
            cv.make_docx(target)
        else:
            cv.convert(target, multi_processing=mode == "workers", cpu_count=1)
    payload = BytesIO(target.getvalue())
    with ZipFile(payload) as package:
        assert package.testzip() is None
    assert "Leave my input alone" in [p.text for p in Document(payload).paragraphs]


@pytest.mark.parametrize("response", ["exception", None, -1, 0])
@pytest.mark.parametrize("stream", [ShortBuffer, Pipe])
def test_no_retries_after_output_failure(data, response, stream):
    class Broken(stream):
        calls = 0

        def write(self, chunk):
            self.calls += 1
            if self.calls == 1:
                return super().write(chunk)
            if response == "exception":
                raise OSError("disconnected")
            return response

    output = Broken()
    with Converter(stream=data) as cv:
        with pytest.raises(OSError, match="disconnected|DOCX output stream"):
            cv.convert(output)
    gc.collect()
    assert output.calls == 2


def test_text_stream_rejected_before_debug_files_change(data, tmp_path):
    with Converter(stream=data) as cv, pytest.raises(TypeError, match="binary stream"):
        cv.debug_page(0, StringIO(), tmp_path / "plot.pdf", tmp_path / "layout.json")
    assert not list(tmp_path.iterdir())


class EmptyBuffer(BytesIO):
    def __bool__(self):
        return False


@pytest.mark.parametrize("mode", ["converter", "shortcut", "batch"])
def test_falsey_destination_never_selects_implicit_filename(data, tmp_path, mode):
    source = tmp_path / "file.pdf"
    source.write_bytes(data)
    sibling = source.with_suffix(".docx")
    sibling.write_bytes(b"unrelated file")
    target = EmptyBuffer()
    if mode == "converter":
        with Converter(source) as cv:
            cv.convert(target)
    else:
        parse(source, target, batch_size=1 if mode == "batch" else None)
    assert sibling.read_bytes() == b"unrelated file"
    assert "Leave my input alone" in [p.text for p in Document(BytesIO(target.getvalue())).paragraphs]


def test_current_position_and_flush_are_preserved(data):
    class Buffer(ShortBuffer):
        flushes = 0

        def flush(self):
            self.flushes += 1
            return super().flush()

    output = Buffer(b"prefix")
    output.seek(6)
    with Converter(stream=data) as cv:
        cv.convert(output)
    assert output.getvalue().startswith(b"prefixPK")
    assert output.flushes and not output.closed
    with ZipFile(output) as package:
        assert package.testzip() is None


@pytest.mark.parametrize("mode", ["convert", "convert_batched", "make_docx", "debug_page"])
def test_rewound_docx_is_rejected_without_overwriting(data, tmp_path, mode):
    target = BytesIO()
    with fitz.open() as pdf:
        for i in range(15):
            pdf.new_page().insert_text((36, 80), f"Previous page {i}")
        with Converter(stream=pdf.tobytes()) as cv:
            cv.convert(target)
    previous = target.getvalue()
    target.seek(0)
    with Converter(stream=data) as cv:
        with pytest.raises(ValueError, match="stream must be at the end"):
            if mode == "debug_page":
                cv.debug_page(0, target, tmp_path / "plot.pdf", tmp_path / "layout.json")
            elif mode == "make_docx":
                cv.parse().make_docx(target)
            else:
                getattr(cv, mode)(target)
        assert target.tell() == 0 and target.getvalue() == previous
        assert not list(tmp_path.iterdir())
        target.truncate()
        cv.convert(target)
    assert [p.text for p in Document(target).paragraphs if p.text] == ["Leave my input alone"]


@pytest.mark.parametrize("mode", ["convert", "convert_batched"])
def test_stream_position_checked_after_progress(data, mode):
    target = BytesIO(b"preserve")
    target.seek(0, 2)
    with Converter(stream=data) as cv, pytest.raises(ValueError, match="stream must be at the end"):
        getattr(cv, mode)(target, on_progress=lambda *_: target.seek(2))
    assert target.tell() == 2 and target.getvalue() == b"preserve"


def test_nonseekable_stream_with_seek_method(data):
    class Sequential(ShortBuffer):
        def seekable(self):
            return False

        def seek(self, *args):
            raise OSError("sequential writer")

    target = Sequential()
    with Converter(stream=data) as cv:
        cv.convert(target)
    with ZipFile(BytesIO(target.getvalue())) as package:
        assert package.testzip() is None
