"""Discarded pages must not cost a font scan or spoil selected pages."""

from docx import Document
import pymupdf
import pytest

from pdf2docx import Converter
from pdf2docx.font.Fonts import Fonts


@pytest.fixture
def source():
    with pymupdf.open() as doc:
        for index in range(6):
            page = doc.new_page()
            page.insert_text((42, 42), f"Page {index + 1}")
        return doc.tobytes()


@pytest.mark.parametrize("action", ["convert", "batch", "tables", "parse"])
def test_only_selected_pages_contribute_fonts(action, monkeypatch, source, tmp_path):
    original = pymupdf.Page.get_fonts
    scans = []

    def scan(page):
        scans.append(page.number)
        if page.number not in (1, 5):
            raise AssertionError("Accessed an unrelated font resource")
        return original(page)

    monkeypatch.setattr(pymupdf.Page, "get_fonts", scan)
    pages = [-1, 1, 5, 1]
    output = tmp_path / "excerpt.docx"
    with Converter(stream=source) as converter:
        if action == "batch":
            converter.convert_batched(output, pages=pages, batch_size=1)
        elif action == "convert":
            converter.convert(output, pages=pages)
        elif action == "parse":
            converter.parse(pages=pages).make_docx(output)
        else:
            assert converter.extract_tables(pages=pages) == []
    assert scans == [1, 5]
    if action != "tables":
        assert [p.text for p in Document(output).paragraphs if p.text] == [
            "Page 2",
            "Page 6",
        ]


def test_empty_selection_never_reads_fonts(monkeypatch, source):
    def fail(*args):
        raise AssertionError("No font scans expected")

    monkeypatch.setattr(pymupdf.Page, "get_fonts", fail)
    with Converter(stream=source) as converter:
        assert converter.extract_tables(end=0) == []


def test_full_document_extract_still_reads_shared_font_once(monkeypatch, source):
    original = pymupdf.Document.extract_font
    calls = []

    def scan(doc, xref):
        calls.append(xref)
        return original(doc, xref)

    monkeypatch.setattr(pymupdf.Document, "extract_font", scan)
    with pymupdf.open(stream=source) as doc:
        fonts = Fonts.extract(doc)
        assert len(fonts) == len(calls) == 1
        assert fonts.get("Helvetica").name == "Helvetica"
