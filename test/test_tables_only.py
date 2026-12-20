"""Preserve native Word tables while leaving surrounding PDF content out."""

from io import BytesIO
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import ConversionException, Converter


SAMPLES = Path(__file__).parent / "samples"


def sample():
    with fitz.open() as pdf:
        for i in range(5):
            page = pdf.new_page(width=360, height=430)
            page.insert_text((35, 25), "Unwanted header")
            page.insert_text((35, 410), f"Page {i+1}")
            page.insert_text((35, 80), "Unwanted paragraph")
            if i % 2 == 0:
                continue
            for top in (110, 255):
                for y in (top, top + 45, top + 90):
                    page.draw_line((35, y), (325, y))
                for x in (35, 180, 325):
                    page.draw_line((x, top), (x, top + 90))
                page.insert_text((45, top + 25), f"Table {i}-{top}", fontname="hebo")
                page.insert_text((190, top + 25), "Heading")
                page.insert_text((45, top + 70), "Area")
                page.insert_text((190, top + 70), "41")
        return pdf.tobytes()


@pytest.mark.parametrize("mode", ["ordinary", "worker", "batch", "restore", "cli"])
def test_table_filter_in_all_modes(mode, tmp_path):
    source = tmp_path / "report.pdf"
    source.write_bytes(sample())
    output = tmp_path / "tables.docx"
    progress = []
    options = dict(tables_only=True, page_bookmarks=True, headers_footers="word")
    with Converter(source) as cv:
        if mode == "restore":
            cv.parse()
            before = cv.store()
            cv.restore(before)
            with pytest.warns(DeprecationWarning, match="make_docx.*headers_footers"):
                cv.make_docx(output, **options)
            assert cv.store() == before
            full = BytesIO()
            cv.make_docx(full)
            assert len(Document(full).sections) == 5
        elif mode == "cli":
            result = subprocess.run(
                [sys.executable, "-m", "pdf2docx", "convert", source, output,
                 "--tables_only", "--page_bookmarks", "--headers_footers=word"],
                capture_output=True, text=True, timeout=45,
            )
            assert result.returncode == 0, result.stderr
        else:
            options["on_progress"] = lambda done, count: progress.append((done, count))
            if mode == "batch":
                cv.convert_batched(output, batch_size=1, **options)
            else:
                cv.convert(output, multi_processing=mode == "worker", cpu_count=2, **options)
            assert progress == [(i, 5) for i in range(1, 6)]
            assert not cv.skipped_pages
    doc = Document(output)
    assert len(doc.sections) == 2
    assert [t.cell(0, 0).text for t in doc.tables] == [
        "Table 1-110", "Table 1-255", "Table 3-110", "Table 3-255",
    ]
    assert doc.tables[0].cell(0, 0).paragraphs[0].runs[0].bold
    assert not any(p.text.strip() for p in doc.paragraphs)
    assert doc.element.body.xpath(".//w:bookmarkStart/@w:name") == ["PdfPage2", "PdfPage4"]
    with ZipFile(output) as archive:
        assert not any(name.startswith(("word/footer", "word/header")) for name in archive.namelist())


@pytest.mark.parametrize("batch", [False, True])
def test_no_matching_table_does_not_touch_an_existing_output(batch, tmp_path):
    output = tmp_path / "keep.docx"
    output.write_bytes(b"original")
    with Converter(stream=sample()) as cv:
        action = cv.convert_batched if batch else cv.convert
        with pytest.raises(ConversionException, match="No matching tables"):
            action(output, tables_only=True, pages=[0, -1])
        with pytest.raises(TypeError, match="tables_only"):
            action(output, tables_only=1)
    assert output.read_bytes() == b"original"
    assert list(tmp_path.iterdir()) == [output]


def test_tables_only_respects_extraction_filter_and_preserves_layout():
    with Converter(SAMPLES / "demo-table.pdf") as cv:
        cv.parse()
        original = cv.store()
        counts = []
        for include in (False, True):
            buf = BytesIO()
            cv.make_docx(buf, tables_only=True, extract_stream_table=include)
            count = len(Document(buf).tables)
            counts.append(count)
            assert count == sum(len(p.extract_tables(extract_stream_table=include)) for p in cv.pages)
        assert counts[1] > counts[0] > 0
        assert cv.store() == original


def test_nested_tables_stay_in_their_parent_cells():
    buf = BytesIO()
    with Converter(SAMPLES / "demo-table-nested.pdf") as cv:
        cv.convert(buf, tables_only=True)
    doc = Document(buf)
    assert any(c.tables for table in doc.tables for c in table._cells)
    assert not any(p.text.strip() for p in doc.paragraphs)
