"""Resolve relative input names once, even when directories change."""

from io import BytesIO

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter


@pytest.fixture
def folders(tmp_path, monkeypatch):
    for label in ("original", "other"):
        folder = tmp_path / label
        folder.mkdir()
        with fitz.open() as pdf:
            pdf.new_page().insert_text((30, 90), f"Contents of {label}")
            pdf.save(folder / "paper.pdf")
    monkeypatch.chdir(tmp_path / "original")
    return tmp_path / "original", tmp_path / "other"


@pytest.mark.parametrize("mode", ["default", "direct", "restored", "workers"])
def test_implicit_path_always_beside_the_opened_pdf(folders, monkeypatch, mode):
    original, other = folders
    unrelated = other / "paper.docx"
    unrelated.write_bytes(b"keep me")
    with Converter("paper.pdf") as cv:
        assert cv.filename_pdf == "paper.pdf"
        monkeypatch.chdir(other)
        if mode in ("default", "workers"):
            cv.convert(multi_processing=mode == "workers", cpu_count=1)
        else:
            cv.parse()
            if mode == "restored":
                cv.restore(cv.store())
            cv.make_docx()
    assert unrelated.read_bytes() == b"keep me"
    doc = Document(original / "paper.docx")
    assert "Contents of original" in [p.text for p in doc.paragraphs]


def test_workers_do_not_read_an_input_namesake(folders, monkeypatch):
    _, other = folders
    out = BytesIO()
    with Converter("paper.pdf") as cv:
        monkeypatch.chdir(other)
        cv.convert(out, multi_processing=True, cpu_count=1)
    assert "Contents of original" in [p.text for p in Document(out).paragraphs]
