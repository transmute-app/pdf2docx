'''PDF to Docx Converter.'''
from io import BytesIO
from itertools import zip_longest
import json
import logging
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from weakref import ref

import pymupdf as fitz
from docx import Document

from .api_types import (
    CancelCallback, DocumentOutput, PageSelection, PathInput, ProgressCallback,
)
from .common.docx import save_staged_docx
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
from .settings import conversion_settings
from .table.csv_export import write_tables_csv
from .table.continuation import TableCollector
from .table.word import finish_document, render_page
from .image.ImageSettings import ImageSettings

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
    '''The ``PDF`` to ``docx`` converter.
    
    * Read PDF file with ``PyMuPDF`` to get raw layout data page by page, including text,
      image, drawing and its properties, e.g. boundary box, font, size, image width, height.
    * Analyze layout in document level, e.g. page header, footer and margin.
    * Parse page layout to docx structure, e.g. paragraph and its properties like indentation, 
      spacing, text alignment; table and its properties like border, shading, merging. 
    * Finally, generate docx with ``python-docx``.
    '''

    def __init__(
        self, pdf_file: PathInput | None = None, password: str | None = None,
        stream: bytes | bytearray | BytesIO | None = None
    ):
        '''Initialize fitz object with given pdf file path.

        Args:
            pdf_file (str or path-like): pdf file path.
            stream (bytes, bytearray or BytesIO): PDF data in memory. A buffer is read
                from the beginning without changing its position or taking ownership.
            password (str): Password for encrypted pdf. Default to None if not encrypted.
        '''
        # fitz object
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

        if stream:
            self._fitz_doc = fitz.Document(stream=stream)

        else:
            self._fitz_doc = fitz.Document(self.filename_pdf)

        # initialize empty pages container
        self._pages = Pages()
        self._next_stage: str | None = None
        self._source_page_count = len(self._fitz_doc)
        self._source_version = self._fitz_doc.version_count


    @property
    def fitz_doc(self): return self._fitz_doc    

    @property
    def pages(self): return self._pages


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
        '''Default parsing parameters.'''
        return {
            'debug'                          : False,  # plot layout if True
            'ocr'                            : 0,      # 1 recognizes scans, 2 reads existing hidden text
            'ocr_language'                   : 'eng',  # Tesseract language names joined with +
            'ocr_dpi'                        : 240,    # resolution for full-page OCR
            'tessdata'                       : None,   # optional local language model directory
            'sort'                           : False,  # sort text by reading position during extraction
            'headers_footers'                : 'off',  # move repeated text into Word margins or omit it
            'line_numbers'                   : 'off',  # native numbering or removal on manuscripts
            'page_bookmarks'                 : False,  # label original PDF page boundaries in Word
            'heading_styles'                 : 'off',  # use 'outline' for Word headings from PDF bookmarks
            'ignore_page_error'              : False,  # opt into partial results on page errors
            'multi_processing'               : False,  # convert pages with multi-processing if True
            'cpu_count'                      : 0,      # working cpu count when convert pages with multi-processing
            'min_section_height'             : 20.0,   # The minimum height of a valid section.
            'connected_border_tolerance'     : 0.5,    # two borders are intersected if the gap lower than this value
            'max_border_width'               : 6.0,    # max border width
            'min_border_clearance'           : 2.0,    # the minimum allowable clearance of two borders
            'float_image_ignorable_gap'      : 5.0,    # float image if the intersection exceeds this value
            'font_substitutions'            : {},     # PDF face or family to Word font
            'text_scale'                    : 1.0,    # horizontal scale of editable text
            'page_margin_factor_top'         : 0.5,    # [0,1] reduce top margin by factor
            'page_margin_factor_bottom'      : 0.5,    # [0,1] reduce bottom margin by factor
            'shape_min_dimension'            : 2.0,    # ignore shape if both width and height is lower than this value
            'max_line_spacing_ratio'         : 1.5,    # maximum line spacing ratio: line spacing / line height
            'line_overlap_threshold'         : 0.9,    # [0,1] delete line if the intersection to other lines exceeds this value
            'line_break_width_ratio'         : 0.5,    # break line if the ratio of line width to entire layout bbox is lower than this value
            'line_break_free_space_ratio'    : 0.1,    # break line if the ratio of free space to entire line exceeds this value
            'line_separate_threshold'        : 5.0,    # two separate lines if the x-distance exceeds this value
            'new_paragraph_free_space_ratio' : 0.85,   # new paragraph if the ratio of free space to line height exceeds this value
            'lines_left_aligned_threshold'   : 1.0,    # left aligned if d_x0 of two lines is lower than this value (Pt)
            'lines_right_aligned_threshold'  : 1.0,    # right aligned if d_x1 of two lines is lower than this value (Pt)
            'lines_center_aligned_threshold' : 2.0,    # center aligned if delta center of two lines is lower than this value
            'ignore_images'                  : False,  # omit bitmaps and rendered graphics
            **vars(ImageSettings()),
            'clip_image_res_ratio'           : 4.0,    # resolution ratio (to 72dpi) when clipping page image
            'min_svg_gap_dx'                 : 15.0,   # merge adjacent vector graphics if the horizontal gap is less than this value
            'min_svg_gap_dy'                 : 2.0,    # merge adjacent vector graphics if the vertical gap is less than this value
            'min_svg_w'                      : 2.0,    # ignore vector graphics if the bbox width is less than this value
            'min_svg_h'                      : 2.0,    # ignore vector graphics if the bbox height is less than this value
            'tables_only'                    : False,  # write only table content to Word
            'join_tables'                    : False,  # reflow a continued grid as one Word table
            'extract_stream_table'           : False,  # don't consider stream table when extracting tables
            'rasterize_equations'           : False,  # keep displayed formulas together as pictures
            'rasterize_bar_charts'          : True,   # keep dense bar charts and their labels together
            'parse_lattice_table'            : True,   # whether parse lattice table or not; may destroy the layout if set False
            'parse_stream_table'             : True,   # whether parse stream table or not; may destroy the layout if set False
            'delete_end_line_hyphen'         : False,  # delete hyphen at the end of a line
            'raw_exceptions'                 : False,  # Don't swallow exceptions
            'list_not_table'                 : True,   # Avoid treating bullet list as table.
        }

    # -----------------------------------------------------------------------
    # Parsing process: load -> analyze document -> parse pages -> make docx
    # -----------------------------------------------------------------------

    def parse(self, start: int | None = 0, end: int | None = None,
              pages: PageSelection | None = None, **kwargs):
        '''Parse pages, retaining individual character boxes for inspection.

        Conversion and table extraction release these boxes once a page is laid out.
        Parse pages in three steps:
        * open PDF file with ``PyMuPDF``
        * analyze whole document, e.g. page section, header/footer and margin
        * parse specified pages, e.g. paragraph, image and table

        Args:
            start (int, optional): First page to process. Defaults to 0, the first page.
            end (int, optional): Stop before this index. Omit to include the last page.
            pages (list, optional): Range of page indexes to parse. Defaults to None.
            kwargs (dict, optional): Configuration parameters. 
        '''
        settings = conversion_settings(self.default_settings, kwargs)
        self._parse(start, end, pages, settings, compact=False)
        return self


    def _authenticate(self) -> None:
        # encrypted pdf ?
        if self._fitz_doc.needs_pass:
            if not self.password:
                raise ConversionException(f'Require password for {self.filename_pdf}.')

            elif not self._fitz_doc.authenticate(self.password):
                raise ConversionException('Incorrect password.')


    def load_pages(self, start: int | None = 0, end: int | None = None,
                   pages: PageSelection | None = None):
        '''Step 1 of converting process: open PDF file with ``PyMuPDF``, 
        especially for password encrypted file.
        
        Args:
            start (int, optional): First page to process. Defaults to 0, the first page.
            end (int, optional): Stop before this index. Omit to include the last page.
            pages (list, optional): Range of page indexes to parse. Defaults to None.
        '''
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
        settings = conversion_settings(self.default_settings, kwargs)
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
        settings = conversion_settings(self.default_settings, kwargs)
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
        self._pages.parse(self.fitz_doc, finalize=True, compact=compact, **settings)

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
        '''Step 4 of converting process: create docx file with converted pages.
        
        Args:
            filename_or_stream (str, file-like): docx file to write.
            tables_only (bool): Write just the selected tables to Word.
            page_bookmarks (bool): Mark the start of each source page with a Word bookmark.
            kwargs (dict, optional): Configuration parameters.
        '''
        logger.info('[4/4] Creating pages...')

        kwargs = conversion_settings(self.default_settings, kwargs)
        # check parsed pages
        parsed_pages = list(filter(
            lambda page: page.finalized and not page.failed, self._pages
        ))
        if not parsed_pages:
            raise ConversionException('No parsed pages. Please parse page first.')

        if filename_or_stream is None:
            if self._source_path is not None:
                filename_or_stream = self._source_path.with_suffix(".docx")
            else:
                raise ConversionException("Please specify a docx file name or a file-like object to write.")

        destination = document_destination(filename_or_stream)
        self._check_destination(destination)

        docx_file = Document()
        completed: list[Page] = []
        num_pages = len(parsed_pages)
        for i, page in enumerate(parsed_pages, start=1):
            logger.info("(%d/%d) Page %d", i, num_pages, page.id + 1)
            with page_operation(page, "rendering", kwargs):
                render_page(page, docx_file, kwargs)
            if page.failed:
                # A failed page may already have appended paragraphs, media
                # and relationships. Rebuild only on explicit recovery, without
                # replaying progress events or retaining the failed content.
                docx_file = Document()
                for previous in completed:
                    checkpoint()
                    render_page(previous, docx_file, kwargs)
            else:
                completed.append(page)
            if on_progress is not None:
                on_progress(i, num_pages)
        if not completed:
            raise ConversionException("No pages were rendered successfully.")

        checkpoint()
        finish_document(docx_file, kwargs)
        if not isinstance(destination, Path):
            save_docx_stream(docx_file, destination)
            return

        with TemporaryDirectory(dir=destination.parent) as scratch:
            save_staged_docx(docx_file, destination, Path(scratch))


    # -----------------------------------------------------------------------
    # Store / restore parsed results
    # -----------------------------------------------------------------------

    def store(self):
        '''Store parsed pages in dict format.'''
        return {
            'filename': os.path.basename(self.filename_pdf or ""),
            'page_cnt': len(self._pages), # count of all pages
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
        '''Load parsed pages from specified JSON file.'''
        with open(filename, 'r', encoding='utf-8') as f:
            data = json.load(f)
        self.restore(data, merge=merge)


    # -----------------------------------------------------------------------
    # high level methods, e.g. convert, extract table
    # -----------------------------------------------------------------------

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

        with conversion_limits(timeout, should_cancel), staged_files(*targets) as files:
            with fitz.Document() as debug_doc:
                kwargs.update(debug=True, debug_doc=debug_doc)
                settings = conversion_settings(self.default_settings, kwargs)
                if settings["multi_processing"]:
                    raise ValueError("Debug mode cannot run with multiprocessing")
                self.parse(pages=[i], **settings)
                output = files[2] if word is not None else BytesIO()
                self.make_docx(output, on_progress=on_progress, **settings)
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
        """Convert specified PDF pages to docx file.

        Args:
            docx_filename (str, file-like, optional): docx file to write. Defaults to None.
            timeout (float, optional): Positive deadline in seconds, checked between stages.
            should_cancel (callable, optional): Return true to raise ConversionCancelled.
            on_progress (callable, optional): Called with (completed, total) after
                each page render attempt in the parent process, before saving.
            start (int, optional): First page to process. Defaults to 0, the first page.
            end (int, optional): Stop before this index. Omit to include the last page.
            pages (list, optional): Range of page indexes. Defaults to None.
            font_substitutions (dict): Map PDF font faces or families to Word font names.
            headers_footers (str): Keep repeated labels inline ('off'), use Word margins
                ('word') or leave them out ('remove').
            ocr (int): Use 1 for local recognition of textless scans or 2 for existing hidden text.
            ocr_language (str): Tesseract languages, e.g. 'eng' or 'eng+spa'.
            ocr_dpi (int): Resolution for scan recognition, in dots per inch.
            tessdata (path-like): Directory containing local Tesseract language models.
            text_scale (float): Horizontal text scale, e.g. 0.98 for narrower text.
            line_numbers (str): Keep manuscript numbers inline ('off'), let Word number
                the lines ('word') or strip a consecutive margin sequence ('remove').
            page_bookmarks (bool): Insert PdfPageN bookmarks for all converted source pages.
            join_tables (bool): Let aligned tables across consecutive pages flow as one Word table.
            ignore_page_error (bool): Skip failed pages and report them in skipped_pages.
            raw_exceptions (bool): Raise original page errors without wrapping or skipping.
            kwargs (dict, optional): Configuration parameters. Defaults to None.

        Refer to :py:meth:`~pdf2docx.converter.Converter.default_settings` for detail of 
        configuration parameters.
        
        .. note::
            Change extension from ``pdf`` to ``docx`` if ``docx_file`` is None.
        
        .. note::
            * ``start`` and ``end`` is counted from zero if ``--zero_based_index=True`` (by default).
            * Start from the first page if ``start`` is omitted.
            * End with the last page if ``end`` is omitted.
        
        .. note::
            ``pages`` has a higher priority than ``start`` and ``end``. ``start`` and ``end`` works only
            if ``pages`` is omitted.

        .. note::
            Workers parse selected pages in independent processes. Python scripts
            using multiprocessing must guard their entry point with __main__.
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
            self.make_docx(docx_filename, on_progress=on_progress, **settings)

            logger.info('Terminated in %.2fs.', perf_counter()-t0)


    def convert_batched(self, output: DocumentOutput, *, batch_size: int = 10,
                        clear_mupdf_cache: bool = False,
                        start: int | None = 0, end: int | None = None,
                        pages: PageSelection | None = None, on_progress: ProgressCallback | None = None,
                        timeout: float | None = None, should_cancel: CancelCallback | None = None,
                        **kwargs):
        """Write to a path or a binary stream, releasing layouts between batches.

        Page selection follows convert(): pages takes priority over the
        half-open start/end range. Layout settings override default_settings.

        Image data and the package are staged beside a path or in the system
        temporary directory for streams. The DOCX structure remains in memory.
        Set clear_mupdf_cache=True to release cached PDF resources after each
        batch. This affects other documents in the process and may slow reuse.
        Page errors leave the destination untouched. Position a seekable stream
        at its end. It stays open. A write error can leave a partial
        copy. This method does not populate the parsed pages collection.
        on_progress(completed, total) runs after each page, before saving.
        timeout in seconds and should_cancel() use the same checkpoints as convert().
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
            options = conversion_settings(self.default_settings, kwargs)
            if kwargs.get("multi_processing") or kwargs.get("debug") or kwargs.get("cpu_count"):
                raise ValueError("Batched conversion does not support multiprocessing or debug mode")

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
        '''Extract table contents from specified PDF pages.

        Args:
            start (int, optional): First page to process. Defaults to 0, the first page.
            end (int, optional): Stop before this index. Omit to include the last page.
            pages (list, optional): Range of page indexes. Defaults to None.
            include_metadata (bool): Include page index, bounds, table kind and a possible title.
            join_tables (bool): Combine aligned ruled tables at consecutive page boundaries.
                Joined metadata includes the source parts and their row ranges.
            kwargs (dict, optional): Configuration parameters. Defaults to None.
        
        Returns:
            list: Lists of rows by default, or dictionaries with rows and metadata.
        '''
        if not isinstance(include_metadata, bool):
            raise TypeError("include_metadata must be a boolean")
        with conversion_limits(timeout, should_cancel):
            tables = self._extract_tables(start, end, pages, kwargs, include_metadata, join_tables)
            checkpoint()
            return tables

    def _extract_tables(self, start, end, pages, kwargs, include_metadata=False, join_tables=False):
        if not isinstance(join_tables, bool):
            raise TypeError("join_tables must be a boolean")
        # parsing pages first
        settings = conversion_settings(self.default_settings, kwargs)
        self._parse(start, end, pages, settings)

        # get parsed tables
        tables = []
        collector = TableCollector() if join_tables else None
        for page in self._pages:
            if page.finalized and not page.failed:
                with page_operation(page, "extracting tables from", settings):
                    records = page.extract_tables(include_metadata=include_metadata or join_tables,
                                                  **settings)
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
            tables = self._extract_tables(start, end, pages, kwargs, join_tables=join_tables)
            write_tables_csv(tables, destination)
            return len(tables)
