"""Page failures must not silently produce partial output."""

from io import BytesIO
from zipfile import ZipFile

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import ConversionException, Converter, MakedocxException, Page, parse
from pdf2docx.page.RawPageFitz import RawPageFitz

STAGES = [
    (RawPageFitz, "restore", "extracting"),
    (RawPageFitz, "parse_section", "analyzing"),
    (Page, "parse", "parsing"),
    (Page, "make_docx", "rendering"),
]


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "invoice.pdf"
    with fitz.open() as pdf:
        for i in range(3):
            page = pdf.new_page(width=300 + i * 10, height=510)
            page.insert_text((20, 30), f"Invoice {i + 1}")
            pix = fitz.Pixmap(fitz.csRGB, (0, 0, 50, 50), False)
            pix.clear_with(i * 60 + 15)
            page.insert_image((20, 60, 70, 110), stream=pix.tobytes())
        pdf.save(path)
    return path


def break_page(monkeypatch, cls, method, exc, *, every=False):
    original = getattr(cls, method)

    def fail(page, *args, **kwargs):
        number = page.id if isinstance(page, Page) else page.page_engine.number
        if number == 1 or every:
            if method == "make_docx":
                # Simulate a failure after writing text, sections and relationships.
                original(page, *args, **kwargs)
                args[0].add_paragraph("Incomplete content")
            raise exc
        return original(page, *args, **kwargs)

    monkeypatch.setattr(cls, method, fail)


@pytest.mark.parametrize(("cls", "method", "operation"), STAGES)
@pytest.mark.parametrize("mode", ["serial", "batch", "shortcut"])
def test_failures_include_page_and_keep_old_file(
    monkeypatch, source, cls, method, operation, mode
):
    out = source.with_suffix(".docx")
    out.write_bytes(b"unchanged")
    cause = ValueError("malformed object")
    break_page(monkeypatch, cls, method, cause)
    error_type = MakedocxException if operation == "rendering" else ConversionException
    with pytest.raises(
        error_type, match=f"{operation} page 2: malformed object"
    ) as caught:
        if mode == "shortcut":
            parse(source, out)
        else:
            with Converter(source) as pdf:
                if mode == "batch":
                    pdf.convert_batched(out, batch_size=1)
                else:
                    pdf.convert(out)
    assert caught.value.__cause__ is cause
    assert out.read_bytes() == b"unchanged"
    assert set(out.parent.iterdir()) == {source, out}


@pytest.mark.parametrize(("cls", "method", "operation"), STAGES)
def test_raw_exceptions_win_over_skip(monkeypatch, source, cls, method, operation):
    error = ValueError("bad page")
    break_page(monkeypatch, cls, method, error)
    with Converter(source) as pdf, pytest.raises(ValueError) as caught:
        pdf.convert(BytesIO(), raw_exceptions=True, ignore_page_error=True)
    assert caught.value is error


@pytest.mark.parametrize(("cls", "method", "operation"), STAGES)
def test_explicit_recovery_reports_skips_and_keeps_complete_pages(
    monkeypatch, source, cls, method, operation, caplog
):
    out = BytesIO()
    events = []
    break_page(monkeypatch, cls, method, ValueError("private text"))
    with Converter(source) as pdf:
        pdf.convert(
            out, ignore_page_error=True, on_progress=lambda *args: events.append(args)
        )
        assert pdf.skipped_pages == (1,)
        saved = pdf.store()
        assert [page["id"] for page in saved["pages"]] == [0, 2]
        pdf.convert(BytesIO(), pages=[0])
        assert not pdf.skipped_pages
    with Converter(source) as restored:
        restored.restore(saved)
        assert restored.skipped_pages == (1,)
    doc = Document(out)
    assert [p.text for p in doc.paragraphs if p.text] == ["Invoice 1", "Invoice 3"]
    assert [s.page_width.pt for s in doc.sections] == [300, 320]
    with ZipFile(out) as archive:
        assert len([n for n in archive.namelist() if n.startswith("word/media/")]) == 2
    total = 3 if operation == "rendering" else 2
    assert events == [(i, total) for i in range(1, total + 1)]
    assert "Skipping page 2" in caplog.text
    assert "private text" not in caplog.text


@pytest.mark.parametrize(
    "exc", [OSError("disk full"), MemoryError(), KeyboardInterrupt()]
)
def test_resource_failures_and_interrupts_are_never_ignored(monkeypatch, source, exc):
    break_page(monkeypatch, Page, "parse", exc)
    with Converter(source) as pdf, pytest.raises(type(exc)) as caught:
        pdf.convert(BytesIO(), ignore_page_error=True)
    assert caught.value is exc


@pytest.mark.parametrize("method", ["parse", "make_docx"])
def test_no_empty_success_when_all_pages_fail(monkeypatch, source, method):
    break_page(monkeypatch, Page, method, ValueError(), every=True)
    with (
        Converter(source) as pdf,
        pytest.raises(ConversionException, match="No .*pages"),
    ):
        pdf.convert(ignore_page_error=True)
    assert not source.with_suffix(".docx").exists()


def test_table_extraction_reports_page_errors(monkeypatch, source):
    break_page(monkeypatch, Page, "extract_tables", RuntimeError("bad row"))
    with Converter(source) as pdf:
        with pytest.raises(ConversionException, match="page 2: bad row"):
            pdf.extract_tables()
        assert pdf.extract_tables(ignore_page_error=True) == []
        assert pdf.skipped_pages == (1,)


def test_failed_batch_never_opts_into_recovery(monkeypatch, source):
    break_page(monkeypatch, Page, "parse", ValueError("bad page"))
    with Converter(source) as pdf, pytest.raises(ConversionException, match="page 2"):
        with pytest.warns(DeprecationWarning, match="convert_batched.*ignore_page_error"):
            pdf.convert_batched(source.with_suffix(".docx"), ignore_page_error=True)
    assert not source.with_suffix(".docx").exists()


def test_shortcut_propagates_failing_progress_callback(source):
    def stop(*args):
        raise LookupError("callback stopped")

    with pytest.raises(LookupError, match="callback stopped"):
        parse(source, on_progress=stop)
    assert not source.with_suffix(".docx").exists()


@pytest.mark.parametrize(("cls", "method", "operation"), STAGES[:3])
def test_failed_step_needs_a_fresh_selection(monkeypatch, source, cls, method, operation):
    with Converter(source) as pdf:
        pdf.load_pages()
        if cls is Page:
            pdf.parse_document()
        step = pdf.parse_pages if cls is Page else pdf.parse_document
        with monkeypatch.context() as patch:
            break_page(patch, cls, method, ValueError("broken"))
            with pytest.raises(ConversionException, match=f"{operation} page 2"):
                step()
        with pytest.raises(ConversionException, match="load_pages"):
            step()
        pdf.load_pages().parse_document().parse_pages()
        assert all(page.finalized for page in pdf.pages)
