"""Exercise optional MuPDF cache eviction at batch boundaries."""

from io import BytesIO
from zipfile import ZipFile

import pymupdf as fitz
import pytest

from pdf2docx import ConversionCancelled, Converter, parse


@pytest.fixture
def report(tmp_path):
    path = tmp_path / "catalog.pdf"
    with fitz.open() as pdf:
        pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 60, 50))
        pix.clear_with(127)
        for i in range(3):
            page = pdf.new_page()
            page.insert_text((40, 80), f"Product {i}")
            page.insert_image((40, 100, 100, 150), pixmap=pix)
        pdf.save(path)
    return path


def word_parts(output):
    with ZipFile(output) as docx:
        return {name: docx.read(name) for name in docx.namelist() if name.startswith("word/")}


def test_cache_control_is_opt_in_and_preserves_shared_images(report, monkeypatch):
    events = []
    shrink = fitz.TOOLS.store_shrink

    def clear(amount):
        events.append(("clear", amount))
        return shrink(amount)

    monkeypatch.setattr(fitz.TOOLS, "store_shrink", staticmethod(clear))
    normal, compact = BytesIO(), BytesIO()
    with fitz.open(report) as other:
        before = other[0].get_pixmap().samples
        parse(report, normal, batch_size=2)
        assert events == []
        parse(report, compact, batch_size=2, clear_mupdf_cache=True,
              on_progress=lambda *step: events.append(step))
        assert events == [(1, 3), (2, 3), ("clear", 100), (3, 3), ("clear", 100)]
        assert other[0].get_pixmap().samples == before

    parts = word_parts(compact)
    assert len([key for key in parts if key.startswith("word/media/")]) == 1
    assert parts == word_parts(normal)


@pytest.mark.parametrize("value", [1, "False", None, 0])
def test_cache_control_requires_boolean_and_batched_output(report, value, monkeypatch):
    calls = []
    monkeypatch.setattr(fitz.TOOLS, "store_shrink", staticmethod(calls.append))
    output = report.with_suffix(".docx")
    output.write_bytes(b"existing")
    with Converter(report) as pdf, pytest.raises(TypeError, match="clear_mupdf_cache"):
        pdf.convert_batched(output, clear_mupdf_cache=value)
    assert output.read_bytes() == b"existing"
    assert calls == []


def test_cache_control_requires_batch_size(report):
    with pytest.raises(ValueError, match="requires batch_size"):
        parse(report, clear_mupdf_cache=True)
    assert not report.with_suffix(".docx").exists()


def test_cancelled_batch_still_releases_resources(report, monkeypatch):
    calls = []
    monkeypatch.setattr(fitz.TOOLS, "store_shrink", staticmethod(calls.append))
    output = BytesIO()
    with Converter(report) as converter, pytest.raises(ConversionCancelled):
        converter.convert_batched(output, batch_size=1, clear_mupdf_cache=True,
                                  should_cancel=lambda: bool(calls))
    assert calls == [100, 100]
    assert output.getvalue() == b""
