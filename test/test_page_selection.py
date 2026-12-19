"""Selection semantics shared by the converter, batched writer and commands."""

from io import BytesIO

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter, parse
from pdf2docx.main import PDF2DOCX
from pdf2docx.selection import page_indexes, selection


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "report.pdf"
    with fitz.open() as pdf:
        for number in range(1, 5):
            pdf.new_page().insert_text((40, 40), f"Page {number}")
        pdf.save(path)
    return path


def contents(destination):
    return [p.text for p in Document(destination).paragraphs if p.text]


@pytest.mark.parametrize("batch_size", [None, 1, 3])
def test_generator_overrides_range_and_deduplicates(source, tmp_path, batch_size):
    out = tmp_path / "output.docx"
    pages = (n for n in [-1, 1, 3, -3])
    parse(source, out, pages=pages, start=3, end=0, batch_size=batch_size)
    assert contents(out) == ["Page 2", "Page 4"]


@pytest.mark.parametrize("arguments, expected", [
    ({"pages": -1}, ["Page 4"]),
    ({"pages": 1}, ["Page 1"]),
    ({"pages": [3, -1, -2, 1]}, ["Page 1", "Page 3", "Page 4"]),
    ({"start": -2}, ["Page 3", "Page 4"]),
    ({"start": 2, "end": -1}, ["Page 2", "Page 3"]),
    ({"end": 2}, ["Page 1"]),
    ({"start": 1, "end": 3}, ["Page 1", "Page 2"]),
])
def test_one_based_selection(source, arguments, expected):
    output = BytesIO()
    parse(source, output, zero_based_index=False, **arguments)
    assert contents(output) == expected


@pytest.mark.parametrize("args", [{"pages": 0}, {"pages": [2, 0]}, {"start": 0}, {"end": 0}])
def test_one_based_zero_never_means_last_page(source, args):
    with pytest.raises(ValueError, match="one-based"):
        PDF2DOCX.table(source, zero_based_index=False, **args)
    with pytest.raises(ValueError, match="one-based"):
        PDF2DOCX.convert(source, zero_based_index=False, **args)
    assert not source.with_suffix(".docx").exists()


def test_debug_rejects_one_based_zero(source):
    with pytest.raises(ValueError, match="one-based"):
        PDF2DOCX.debug(source, page=0, zero_based_index=False)


@pytest.mark.parametrize("settings", [
    {"pages": [1.9]}, {"pages": [True]}, {"pages": "12"}, {"pages": b"1"},
    {"pages": False}, {"start": 0.4}, {"end": True}, {"pages": [None]},
])
def test_invalid_numbers_never_overwrite_output(source, settings):
    dest = source.with_suffix(".docx")
    dest.write_bytes(b"existing")
    with Converter(source) as converter:
        for method in (converter.convert, converter.convert_batched):
            with pytest.raises(TypeError, match="integer"):
                method(dest, **settings)
            assert dest.read_bytes() == b"existing"


def test_bounds_and_large_selections():
    assert page_indexes(-5, 100, None, 4) == range(4)
    assert page_indexes(3, None, -4, 4) == [0]
    assert page_indexes(0, None, None, 10**9) == range(10**9)
    with pytest.raises(IndexError, match="-5 out of range"):
        page_indexes(0, None, [-5], 4)
    with pytest.raises(TypeError, match="boolean"):
        selection(0, None, [], zero_based="False")
