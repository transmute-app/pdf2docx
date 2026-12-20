"""A caller-owned PDF buffer must not double as the Word destination."""

import gc
from io import BytesIO
from weakref import ref

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter


@pytest.fixture
def data():
    with fitz.open() as pdf:
        pdf.new_page().insert_text((36, 120), "Leave my input alone")
        return pdf.tobytes()


@pytest.mark.parametrize("mode", ["convert", "batch", "workers", "debug", "layout"])
def test_same_buffer_is_never_written(data, tmp_path, mode):
    source = BytesIO(data)
    source.seek(7)
    with Converter(stream=source) as cv:
        assert source.tell() == 7
        with pytest.raises(ValueError, match="source PDF"):
            if mode == "layout":
                cv.parse()
                cv.make_docx(source)
            elif mode == "batch":
                cv.convert_batched(source)
            elif mode == "debug":
                cv.debug_page(0, source, tmp_path / "plot.pdf", tmp_path / "data.json")
            else:
                cv.convert(source, multi_processing=mode == "workers")
        assert source.tell() == 7 and source.getvalue() == data
        assert not list(tmp_path.iterdir())
        target = BytesIO()
        cv.convert(target)
        assert "Leave my input alone" in [p.text for p in Document(target).paragraphs]
    assert not source.closed and not target.closed


@pytest.mark.parametrize("mode", ["convert", "batch", "workers", "debug"])
def test_converter_does_not_retain_or_rewind_input(data, mode, tmp_path):
    buffer = BytesIO(data)
    original = ref(buffer)
    buffer.seek(0, 2)
    with Converter(stream=buffer) as cv:
        assert buffer.tell() == len(data)
        buffer.close()
        del buffer
        gc.collect()
        assert original() is None
        target = BytesIO()
        if mode == "debug":
            cv.debug_page(0, target, tmp_path / "plot.pdf", tmp_path / "data.json")
        elif mode == "batch":
            cv.convert_batched(target)
        else:
            cv.convert(target, multi_processing=mode == "workers", cpu_count=1)
        assert "Leave my input alone" in [p.text for p in Document(target).paragraphs]


class EmptyBuffer(BytesIO):
    def __bool__(self):
        return False


def test_bytesio_subclass_is_a_valid_input(data):
    source = EmptyBuffer(data)
    with Converter(stream=source) as cv:
        assert cv.page_count == 1
        with pytest.raises(ValueError, match="source PDF"):
            cv.convert_batched(source)
        with pytest.raises(ValueError, match="source PDF"):
            cv.convert(source)
    assert source.getvalue() == data
