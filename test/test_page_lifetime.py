"""Keep character geometry for inspection and compact finished output layouts."""

import gc
from io import BytesIO
from pathlib import Path
import weakref
from zipfile import ZipFile

import pymupdf
import pytest

from pdf2docx import Converter
from pdf2docx.page.RawPageFitz import RawPageFitz


def sample():
    with pymupdf.open() as doc:
        for i in range(4):
            page = doc.new_page()
            page.insert_text((50, 90), f"Document page {i + 1}")
            page.insert_link({"kind": pymupdf.LINK_URI, "from": page.search_for("Document")[0],
                              "uri": "https://example.org"})
        return doc.tobytes()


def span(page):
    return page.sections[0][0].blocks[0].lines[0].spans[0]


def xml(output):
    with ZipFile(output) as doc:
        return doc.read("word/document.xml")


def test_conversion_finishes_one_page_before_loading_another(monkeypatch):
    original = RawPageFitz.restore
    seen = []
    with Converter(stream=sample()) as pdf:
        def inspect(raw, **kwargs):
            if seen:
                previous = pdf.pages[seen[-1][0]]
                assert previous.finalized
                assert not span(previous).chars
                assert seen[-1][1].page_engine is None
            seen.append((raw.page_engine.number, raw))
            return original(raw, **kwargs)

        monkeypatch.setattr(RawPageFitz, "restore", inspect)
        pdf.convert(BytesIO(), pages=[0, 2, 3])
        assert [i for i, _ in seen] == [0, 2, 3]
        assert all(wrapper.page_engine is None for _, wrapper in seen)


@pytest.mark.parametrize("staged", [False, True])
def test_compact_output_matches_inspection_and_saved_layout(staged):
    expected = BytesIO()
    with Converter(stream=sample()) as pdf:
        if staged:
            pdf.load_pages().parse_document().parse_pages()
        else:
            pdf.parse()
        assert all(span(page).chars for page in pdf.pages)
        pdf.make_docx(expected)
        layout = pdf.store()
        compact = BytesIO()
        pdf.convert(compact)
        assert all(not span(page).chars for page in pdf.pages)
        assert layout == pdf.store()
    replay = BytesIO()
    pdf.make_docx(replay)
    assert xml(compact) == xml(expected) == xml(replay)


def test_nested_table_text_survives_compaction():
    source = Path(__file__).parent / "samples" / "demo-table-nested.pdf"
    with Converter(source) as pdf:
        pdf.parse()
        layout = pdf.store()
        expected = pdf.pages[0].extract_tables(extract_stream_table=True)
        assert pdf.extract_tables(extract_stream_table=True) == expected
        assert pdf.store() == layout
        nested = pdf.pages[0].sections[-1][0].blocks[0][1][1].blocks[0]
        spans = [span for row in nested for cell in row if cell
                 for block in cell.blocks.text_blocks for line in block.lines
                 for span in line.spans.text_spans]
        assert spans and all(not item.chars for item in spans)


def test_release_layout_after_an_error_and_reuse(monkeypatch):
    raw_pages = []
    restore = RawPageFitz.restore

    def fail_once(raw, **kwargs):
        raw_pages.append(raw)
        if len(raw_pages) == 1:
            raise ValueError("Bad page")
        return restore(raw, **kwargs)

    monkeypatch.setattr(RawPageFitz, "restore", fail_once)
    with Converter(stream=sample()) as pdf:
        pdf.convert(BytesIO(), ignore_page_error=True)
        assert pdf.skipped_pages == (0,)
        assert all(raw.page_engine is None for raw in raw_pages)
        monkeypatch.setattr(RawPageFitz, "restore", restore)
        raw_pages.clear()
        previous = weakref.ref(pdf.pages[1])
        pdf.clear_layout()
        assert not pdf.pages and not pdf.skipped_pages
        gc.collect()
        assert previous() is None
        pdf.convert(BytesIO(), pages=[0])
        assert pdf.pages[0].finalized
    pdf.clear_layout()
    assert not pdf.pages
