"""Saving a layout or a document must preserve inputs and previous outputs."""

from io import BytesIO
import json
import os

import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.output import check_destinations, staged_files


@pytest.fixture
def source(tmp_path):
    source = tmp_path / "source.pdf"
    with fitz.open() as pdf:
        pdf.new_page().insert_text((40, 60), "Layout content")
        pdf.save(source)
    return source


def test_layout_never_overwrites_its_source(source, tmp_path, monkeypatch):
    original = source.read_bytes()
    alias = tmp_path / "alias.json"
    alias.hardlink_to(source)
    monkeypatch.chdir(tmp_path)
    with Converter(source.name) as pdf:
        pdf.parse()
        monkeypatch.chdir(tmp_path.parent)
        for target in (source, alias):
            with pytest.raises(ValueError, match="source PDF"):
                pdf.serialize(target)
            assert target.read_bytes() == original
    assert source.read_bytes() == original


def test_existing_layout_survives_serialization_error(source, monkeypatch):
    dest = source.with_suffix(".json")
    dest.write_text("previous")

    def fail(data, stream, **kwargs):
        stream.write("partial")
        raise OSError("disk full")

    with Converter(source) as pdf:
        pdf.parse()
        monkeypatch.setattr(json, "dump", fail)
        with pytest.raises(OSError, match="disk full"):
            pdf.serialize(dest)
    assert dest.read_text() == "previous"
    assert set(source.parent.iterdir()) == {dest, source}


def test_layout_replacement_preserves_mode(source):
    dest = source.with_suffix(".json")
    dest.write_text("previous")
    dest.chmod(0o600)
    with Converter(source) as pdf:
        pdf.parse()
        pdf.serialize(dest)
    assert json.loads(dest.read_text(encoding="utf-8"))["page_cnt"] == 1
    if os.name != "nt":
        assert dest.stat().st_mode & 0o777 == 0o600


def test_invalid_destination_and_nonfinite_layout_do_not_create_files(source, monkeypatch):
    with Converter(source) as pdf:
        with pytest.raises(IsADirectoryError):
            pdf.serialize(source.parent)
        monkeypatch.setattr(pdf, "store", lambda: {"bad": float("nan")})
        with pytest.raises(ValueError):
            pdf.serialize(source.with_suffix(".json"))
    assert list(source.parent.iterdir()) == [source]


def test_open_source_as_word_destination_is_rejected(source):
    original = source.read_bytes()
    with Converter(source) as pdf, source.open("r+b") as file:
        with pytest.raises(ValueError, match="source PDF"):
            pdf.convert(file)
        assert not file.closed and file.tell() == 0
        stream = BytesIO()
        stream.name = "result.docx"
        pdf.make_docx(stream)
        assert stream.getvalue().startswith(b"PK")
    assert source.read_bytes() == original


def test_duplicate_outputs_are_rejected_even_if_they_do_not_exist(source):
    dest = source.with_suffix(".json")
    with pytest.raises(ValueError, match="different file"):
        check_destinations(source, dest, os.fsencode(dest))
    assert not dest.exists()


def test_absent_staged_file_keeps_previous_results(tmp_path):
    first, second = tmp_path / "one", tmp_path / "two"
    first.write_text("old")
    with pytest.raises(FileNotFoundError, match="Missing staged output"):
        with staged_files(first, second) as (one, _):
            one.write_text("replacement")
    assert first.read_text() == "old"
    assert list(tmp_path.iterdir()) == [first]
