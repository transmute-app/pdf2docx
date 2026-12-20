'''PDF to Docx Converter.'''
from io import BytesIO
from itertools import zip_longest
import json
import logging
import os
from pathlib import Path
from time import perf_counter
from weakref import ref

import pymupdf as fitz
from docx import Document

from .api_types import (
    CancelCallback, DocumentOutput, PageSelection, ParseSettings, PathInput, ProgressCallback,
    _BatchSettings, _DocumentSettings, _PageSettings, _RenderSettings, _TableSettings,
)
from .common.docx import finish_document
from .common.share import new_page
from .errors import ConversionException, MakedocxException, checkpoint, conversion_limits, page_operation
from .output import (
    absolute_output, check_destinations, check_stream_position, document_destination, save_docx_stream,
    staged_files, write_all,
)
from .page.Page import Page
from .page.Pages import Pages
from .page.inspection import inspect_page
from .page.layout import restore_layout
from .selection import page_indexes
from .settings import conversion_settings, default_settings
from .table.csv_export import write_tables_csv
from .table.continuation import TableCollector
from .table.word import render_page

__all__ = ["Converter", "ConversionException", "MakedocxException"]

logger = logging.getLogger(__name__)


def _file_revision(path: Path) -> tuple[int, int, int, int] | None:
    """Detect common in-place edits and replacements without reading a large PDF twice."""
    try:
        info = path.stat()
    except OSError:
        # Leave open errors to PyMuPDF, including its existing exception types.
        return None
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


class Converter:
    """Convert a PDF to Word or extract its tables.

    Prefer a context manager. Page indexes are zero-based, end is exclusive
    and an explicit pages selection takes precedence over start and end.
    """

    def __init__(
        self, pdf_file: PathInput | None = None, password: str | None = None,
        stream: bytes | bytearray | BytesIO | None = None
    ):
        """Open a path or PDF data in memory, with an optional password.

        A BytesIO source is read from the beginning without changing its
        position or taking ownership.
        """
        self.filename_pdf = os.fspath(pdf_file) if pdf_file else None
        self._source_path = Path(os.fsdecode(self.filename_pdf)).absolute() if self.filename_pdf else None
        self._source_revision = (_file_revision(self._source_path)
                                 if self._source_path is not None and not stream else None)
        self.password = str(password or "")

        # Refer to the caller's buffer only for identity checks. PyMuPDF
        # uses the bytes, so callers may close or release the buffer early.
        self._source_buffer = ref(stream) if isinstance(stream, BytesIO) else None
        if isinstance(stream, BytesIO):
            stream = stream.getvalue()

        if not pdf_file and not stream:
            raise ValueError("Either pdf_file or stream must be given.")

        self._fitz_doc = fitz.Document(stream=stream) if stream else fitz.Document(self.filename_pdf)
        self._pages = Pages()
        self._next_stage: str | None = None
        self._source_page_count = len(self._fitz_doc)
        self._source_version = self._fitz_doc.version_count

    @property
    def fitz_doc(self):
        return self._fitz_doc

    @property
    def pages(self):
        return self._pages

    @property
    def page_count(self) -> int:
        """Current source page count, or its last known value after close()."""
        return self._source_page_count if self._fitz_doc.is_closed else len(self._fitz_doc)

    def inspect(self, start: int | None = 0, end: int | None = None,
                pages: PageSelection | None = None, *, timeout: float | None = None,
                should_cancel: CancelCallback | None = None):
        """Report source page geometry, text counts, images and fonts.

        Selection follows convert(). No OCR or layout analysis is performed.
        The report is JSON-compatible and leaves previously parsed pages intact.
        """
        with conversion_limits(timeout, should_cancel):
            self._authenticate()
            selected = page_indexes(start, end, pages, self.page_count)
            reports = []
            settings = self.default_settings
            for index in selected:
                with page_operation(Page(id=index), "inspecting", settings):
                    reports.append(inspect_page(self._fitz_doc[index]))
            checkpoint()
            return {"page_count": self.page_count, "pages": reports}

    def compare(self, rendered_pdf: PathInput | bytes | bytearray, start: int | None = 0,
                end: int | None = None, pages: PageSelection | None = None, *,
                rendered_password: str | None = None, timeout: float | None = None,
                should_cancel: CancelCallback | None = None):
        """Compare source pages in order with a PDF exported from Word.

        Accepts a path or PDF bytes. The JSON-compatible report measures
        visual similarity and normalized character frequencies. It cannot
        verify reading order or whether Word content is editable.
        """
        from .page.comparison import compare_pages

        if isinstance(rendered_pdf, (bytes, bytearray)):
            path, data = None, rendered_pdf
        else:
            path, data = Path(rendered_pdf).absolute(), None
        with conversion_limits(timeout, should_cancel):
            self._authenticate()
            selected = page_indexes(start, end, pages, self.page_count)
            if path is not None and path.suffix.lower() == ".docx":
                raise ValueError("Export the Word document to PDF before comparing")
            with Converter(path, password=rendered_password, stream=data) as rendered:
                rendered._authenticate()
                if not self.fitz_doc.is_pdf or not rendered.fitz_doc.is_pdf:
                    raise ValueError("Comparison requires two PDF documents")
                settings = self.default_settings
                pairs = []
                for i, j in zip_longest(selected, range(rendered.page_count)):
                    number = i if i is not None else j
                    with page_operation(Page(id=number), "comparing", settings):
                        pairs.append(compare_pages(
                            self.fitz_doc[i] if i is not None else None,
                            rendered.fitz_doc[j] if j is not None else None,
                        ))
                checkpoint()
                return {"page_count": self.page_count, "selected_page_count": len(selected),
                        "rendered_page_count": rendered.page_count, "pages": pairs}

    @property
    def skipped_pages(self) -> tuple[int, ...]:
        """Zero-based indexes skipped by the last best-effort conversion."""
        return tuple(page.id for page in self._pages if page.failed)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()

    def clear_layout(self):
        """Drop parsed pages and skipped indexes without closing the source PDF."""
        self._pages.reset()
        self._next_stage = None

    def close(self):
        """Close the PDF. Parsed pages remain available until clear_layout() or reuse."""
        if not self._fitz_doc.is_closed:
            self._source_page_count = len(self._fitz_doc)
            self._fitz_doc.close()

    @property
    def default_settings(self):
        """Return an independent copy of the regular conversion options."""
        return default_settings()

    def parse(self, start: int | None = 0, end: int | None = None,
              pages: PageSelection | None = None, **kwargs):
        """Analyze selected pages and retain character positions for inspection.

        Pass layout options here and Word output options to make_docx().
        Conversion and table extraction discard character positions per page.
        """
        settings = conversion_settings(self.default_settings, kwargs, "parse", ParseSettings)
        self._parse(start, end, pages, settings, compact=False)
        return self

    def _authenticate(self) -> None:
        if not self._fitz_doc.needs_pass:
            return
        if not self.password:
            raise ConversionException(f"Require password for {self.filename_pdf}.")
        if not self._fitz_doc.authenticate(self.password):
            raise ConversionException("Incorrect password.")

    def load_pages(self, start: int | None = 0, end: int | None = None,
                   pages: PageSelection | None = None):
        """Select pages for a single parse_document().parse_pages() sequence."""
        logger.info('[1/4] Opening document...')
        self._authenticate()
        num = self.page_count
        selected = page_indexes(start, end, pages, num)
        self._pages.reset([Page(id=i, skip_parsing=True) for i in range(num)])
        for i in selected:
            self._pages[i].skip_parsing = False

        self._next_stage = "parse_document"
        return self

    def parse_document(self, **kwargs):
        """Analyze a fresh selection once, before parse_pages()."""
        settings = conversion_settings(self.default_settings, kwargs, "parse_document", _DocumentSettings)
        if self._next_stage != "parse_document":
            raise ConversionException("Call load_pages() before parse_document().")
        logger.info("[2/4] Analyzing document...")
        # A failed attempt may have changed some pages. Require a fresh selection.
        self._next_stage = None
        self._pages.parse(self.fitz_doc, **settings)
        self._next_stage = "parse_pages"
        return self

    def parse_pages(self, **kwargs):
        """Finish an analyzed selection once, retaining character positions."""
        settings = conversion_settings(self.default_settings, kwargs, "parse_pages", _PageSettings)
        if self._next_stage != "parse_pages":
            raise ConversionException("Call load_pages().parse_document() before parse_pages().")
        logger.info("[3/4] Parsing pages...")
        self._next_stage = None
        self._pages._finalize(settings)
        return self

    def _parse(self, start, end, pages, settings, *, compact=True):
        """Finish each page as we go, retaining character positions for inspection only."""
        self.load_pages(start, end, pages)
        self._next_stage = None
        logger.info("[2-3/4] Analyzing and parsing pages...")
        self._pages.parse(self.fitz_doc, finalize=compact, **settings)
        if not compact:
            self._pages._finalize(settings)

    def _check_worker_source(self):
        """Workers reopen a file, so their input must still match the open PDF."""
        if self._fitz_doc.stream is not None:
            return
        if (self._source_revision is None or self._source_path is None or
                _file_revision(self._source_path) != self._source_revision):
            raise ConversionException("The source PDF changed or is unavailable. Reopen it before converting.")

    def _check_destination(self, destination, *others):
        if (destination is not None and self._source_buffer is not None
                and destination is self._source_buffer()):
            raise ValueError("The output must differ from the source PDF")
        check_destinations(self._source_path, destination, *others)

    def make_docx(self, filename_or_stream: DocumentOutput | None = None, *,
                  on_progress: ProgressCallback | None = None, **kwargs):
        """Write a parsed or restored layout to a path or binary stream.

        Choose tables_only, extract_stream_table, join_tables and page_bookmarks
        here. Call parse() again to change how the PDF is read.
        """
        settings = conversion_settings(self.default_settings, kwargs, "make_docx", _RenderSettings)
        self._render(filename_or_stream, on_progress, settings)

    def _render(self, filename_or_stream, on_progress, settings):
        logger.info("[4/4] Creating pages...")
        parsed_pages = [page for page in self._pages if page.finalized and not page.failed]
        if not parsed_pages:
            raise ConversionException('No parsed pages. Please parse page first.')

        if filename_or_stream is None:
            if self._source_path is None:
                raise ConversionException("Please specify a docx file name or a file-like object to write.")
            filename_or_stream = self._source_path.with_suffix(".docx")

        destination = document_destination(filename_or_stream)
        self._check_destination(destination)

        docx_file = Document()
        completed: list[Page] = []
        num_pages = len(parsed_pages)
        for i, page in enumerate(parsed_pages, start=1):
            logger.info("(%d/%d) Page %d", i, num_pages, page.id + 1)
            with page_operation(page, "rendering", settings):
                render_page(page, docx_file, settings)
            if page.failed:
                # A failed page may already have appended paragraphs, media
                # and relationships. Rebuild only on explicit recovery, without
                # replaying progress events or retaining the failed content.
                docx_file = Document()
                for previous in completed:
                    checkpoint()
                    render_page(previous, docx_file, settings)
            else:
                completed.append(page)
            if on_progress is not None:
                on_progress(i, num_pages)
        if not completed:
            raise ConversionException("No pages were rendered successfully.")

        checkpoint()
        finish_document(docx_file, settings)
        if isinstance(destination, Path):
            with staged_files(destination) as (staged,):
                docx_file.save(str(staged))
        else:
            save_docx_stream(docx_file, destination)

    def store(self):
        """Return a JSON-compatible snapshot of finished pages."""
        return {
            'filename': os.path.basename(self.filename_pdf or ""),
            'page_cnt': len(self._pages),
            'pages'   : [page.store() for page in self._pages if page.finalized and not page.failed],
            'skipped' : list(self.skipped_pages),
        }

    def restore(self, data: dict, *, merge: bool = False):
        """Load a saved snapshot for this PDF, replacing the previous selection.

        Set merge=True to combine layouts from separate page selections.
        Pages present in the new snapshot replace their old versions.
        """
        if not isinstance(merge, bool):
            raise TypeError("merge must be a boolean")
        previous = self._pages if merge else ()
        pages = restore_layout((data,), self.page_count, previous=previous)
        self._pages.reset(pages)
        self._next_stage = None

    def serialize(self, filename: PathInput):
        """Replace the layout file only after successfully writing the complete JSON."""
        destination = Path(os.fsdecode(filename))
        self._check_destination(destination)
        with staged_files(destination) as (staged,):
            self._write_layout(staged)

    def _write_layout(self, filename: Path):
        with filename.open("w", encoding="utf-8") as stream:
            json.dump(self.store(), stream, indent=4, allow_nan=False)

    def deserialize(self, filename: PathInput, *, merge: bool = False):
        """Restore a trusted layout from JSON."""
        with open(filename, 'r', encoding='utf-8') as f:
            data = json.load(f)
        self.restore(data, merge=merge)

    def debug_page(self, i: int, docx_filename: DocumentOutput | None = None,
                   debug_pdf: PathInput | None = None, layout_file: PathInput | None = None,
                   *, on_progress: ProgressCallback | None = None, timeout: float | None = None,
                   should_cancel: CancelCallback | None = None, **kwargs):
        """Convert one page and save a PDF of the parsing stages and a JSON layout.

        Default paths are beside the input PDF. For in-memory input pass
        a Word output path, or specify both diagnostic paths explicitly
        when writing the Word document to a stream.
        """
        if docx_filename is None:
            if self._source_path is None:
                raise ValueError("In-memory input requires a Word output path or stream")
            docx_filename = self._source_path.with_suffix(".docx")
        docx_filename = document_destination(docx_filename)
        word = docx_filename if isinstance(docx_filename, Path) else None
        source = self._source_path or word
        if debug_pdf is None or layout_file is None:
            if source is None:
                raise ValueError("Provide debug_pdf and layout_file when using two streams")
            if debug_pdf is None:
                debug_pdf = source.with_name(f"debug_{source.stem}.pdf")
            if layout_file is None:
                layout_file = source.with_name("layout.json")
        plots = Path(debug_pdf).absolute()
        layout = Path(layout_file).absolute()
        self._check_destination(docx_filename, plots, layout)
        targets = [plots, layout]
        if word is not None:
            targets.append(word)

        settings = conversion_settings(self.default_settings, kwargs, "debug_page", _BatchSettings)
        with conversion_limits(timeout, should_cancel), staged_files(*targets) as files:
            with fitz.Document() as debug_doc:
                settings.update(debug=True, debug_doc=debug_doc)
                self._parse(0, None, [i], settings, compact=False)
                output = files[2] if word is not None else BytesIO()
                self._render(output, on_progress, settings)
                checkpoint()
                if not len(debug_doc):
                    # A blank page has no blocks, shapes or sections to plot.
                    page = next(p for p in self._pages if p.finalized)
                    new_page(debug_doc, page.width, page.height, "Empty page")
                debug_doc.save(str(files[0]))

            checkpoint()
            self._write_layout(files[1])
            if word is None:
                check_stream_position(docx_filename)

        # Do not report a late cancellation after writing a caller's stream.
        if isinstance(output, BytesIO):
            write_all(docx_filename, output.getbuffer())

    def convert(self, docx_filename: DocumentOutput | None = None, start: int | None = 0,
                end: int | None = None, pages: PageSelection | None = None, *,
                on_progress: ProgressCallback | None = None, timeout: float | None = None,
                should_cancel: CancelCallback | None = None, **kwargs):
        """Write selected pages to a path or binary stream.

        With a source path, omitting docx_filename writes beside the PDF.
        Use pages for individual indexes or start and end for a half-open range.
        See default_settings for layout, Word and worker options. Multiprocessing
        requires a guarded __main__ entry point.

        on_progress(completed, total) runs after each render attempt before
        saving. A positive timeout in seconds or a true should_cancel() result
        stops conversion at a checkpoint. Page errors raise by default. Use
        ignore_page_error=True to continue and inspect skipped_pages afterwards.
        """
        docx_filename = absolute_output(docx_filename)
        with conversion_limits(timeout, should_cancel):
            t0 = perf_counter()
            logger.info('Start to convert %s', self.filename_pdf)
            settings = conversion_settings(self.default_settings, kwargs)

            if settings['multi_processing']:
                from .workers import parse_in_workers

                self._check_destination(docx_filename)
                self._authenticate()
                indexes = page_indexes(start, end, pages, self.page_count)
                self.clear_layout()
                if indexes:
                    parse_in_workers(self, indexes, settings)
            else:
                self._parse(start, end, pages, settings)
            self._render(docx_filename, on_progress, settings)

            logger.info('Terminated in %.2fs.', perf_counter()-t0)

    def convert_batched(self, output: DocumentOutput, *, batch_size: int = 10,
                        clear_mupdf_cache: bool = False,
                        start: int | None = 0, end: int | None = None,
                        pages: PageSelection | None = None, on_progress: ProgressCallback | None = None,
                        timeout: float | None = None, should_cancel: CancelCallback | None = None,
                        **kwargs):
        """Write selected pages in batches without retaining a parsed layout.

        Selection, progress, timeout and cancellation follow convert(). Batches
        run serially and stop on page errors. The Word structure stays in memory.
        Images and the package are staged on disk before delivery. A seekable
        stream must be at its end and remains open. A write error can leave a
        partial copy. clear_mupdf_cache releases shared PDF resources between
        batches and can slow other conversions in the same process.
        """
        from .batches import convert_batches

        output = absolute_output(output)
        with conversion_limits(timeout, should_cancel):
            if type(batch_size) is not int or batch_size < 1:
                raise ValueError("batch_size must be a positive integer")
            if type(clear_mupdf_cache) is not bool:
                raise TypeError("clear_mupdf_cache must be a boolean")
            destination = document_destination(output)
            self._check_destination(destination)
            self._authenticate()
            options = conversion_settings(self.default_settings, kwargs, "convert_batched", _BatchSettings)

            indexes = page_indexes(start, end, pages, self.page_count)
            if not indexes:
                raise ConversionException("No pages selected.")
            self.clear_layout()
            convert_batches(self.fitz_doc, destination, batch_size, options, indexes,
                            on_progress, clear_mupdf_cache=clear_mupdf_cache)

    def extract_tables(self, start: int | None = 0, end: int | None = None,
                       pages: PageSelection | None = None, *, include_metadata: bool = False,
                       join_tables: bool = False, timeout: float | None = None,
                       should_cancel: CancelCallback | None = None, **kwargs):
        """Return selected tables as rows of cells in reading order.

        include_metadata adds page indexes, bounds, table kind and title.
        join_tables combines aligned grids on consecutive pages and records
        the source row ranges in the metadata.
        """
        if not isinstance(include_metadata, bool):
            raise TypeError("include_metadata must be a boolean")
        with conversion_limits(timeout, should_cancel):
            settings = conversion_settings(self.default_settings, kwargs, "extract_tables", _TableSettings)
            tables = self._extract_tables(start, end, pages, settings, include_metadata, join_tables)
            checkpoint()
            return tables

    def _extract_tables(self, start, end, pages, settings, include_metadata=False, join_tables=False):
        if not isinstance(join_tables, bool):
            raise TypeError("join_tables must be a boolean")
        self._parse(start, end, pages, settings)

        tables = []
        collector = TableCollector() if join_tables else None
        for page in self._pages:
            if page.finalized and not page.failed:
                with page_operation(page, "extracting tables from", settings):
                    records = page.extract_tables(
                        include_metadata=include_metadata or join_tables,
                        extract_stream_table=settings["extract_stream_table"],
                    )
                    if collector is None:
                        tables.extend(records)
                    else:
                        collector.add(page, records)

        if collector is None:
            return tables
        if include_metadata:
            return collector.records
        return [record["rows"] for record in collector.records]

    def export_tables_csv(self, output: PathInput, *, start: int | None = 0,
                          end: int | None = None, pages: PageSelection | None = None,
                          join_tables: bool = False, timeout: float | None = None,
                          should_cancel: CancelCallback | None = None, **kwargs) -> int:
        """Write selected tables to a UTF-8 CSV file and return the table count.

        Use the same selection and settings as extract_tables(). Blank records
        separate tables. Missing cells are empty strings. Formula-like values
        are prefixed with an apostrophe. No tables produces an empty file.
        """
        destination = Path(output).absolute()
        with conversion_limits(timeout, should_cancel):
            self._check_destination(destination)
            settings = conversion_settings(self.default_settings, kwargs, "export_tables_csv", _TableSettings)
            tables = self._extract_tables(start, end, pages, settings, join_tables=join_tables)
            write_tables_csv(tables, destination)
            return len(tables)
