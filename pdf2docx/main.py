'''Entry for ``pdf2docx`` command line.'''
import json
import logging
import sys

import pymupdf
from functools import wraps
from inspect import signature
from pathlib import Path
from .api_types import DocumentOutput, PageSelection, PathInput
from .converter import Converter
from .errors import ConversionException
from .output import absolute_output
from .selection import selection

logger = logging.getLogger(__name__)


class PDF2DOCX:
    '''Convert PDFs to editable Word documents and extract tables.'''

    @staticmethod
    def convert(pdf_file: PathInput, docx_file: DocumentOutput | None = None,
                password: str | None = None, start: int | None = None, end: int | None = None,
                pages: PageSelection | None = None, batch_size: int | None = None, **kwargs):
        '''Convert PDF pages to an editable Word document.

        Args:
            pdf_file (str) : PDF filename to read from.
            docx_file (str, optional): docx filename to write to. Defaults to None.
            password (str): Password for encrypted pdf. Default to None if not encrypted.
            start (int, optional): First page to process. Defaults to the first page.
            end (int, optional): Stop before this index. Omit to include the last page.
            pages (list, optional): Range of pages, e.g. --pages=1,3,5. Defaults to None.
            batch_size (int, optional): Process this many pages at a time.
            clear_mupdf_cache (bool, optional): Clear the process-wide cache after each batch.
            line_numbers (str, optional): 'word' or 'remove' for numbered manuscripts.
            page_bookmarks (bool, optional): Mark each source page with a Word bookmark.
            tables_only (bool, optional): Only write pages with tables and omit surrounding text.
            extract_stream_table (bool, optional): Include inferred tables in tables-only output.
            join_tables (bool, optional): Reflow a continued table as one editable Word table.
            headers_footers (str, optional): 'word' for native headers and footers,
                'remove' to omit repeated labels, or 'off' for the normal layout.
            timeout (float, optional): Stop after this many seconds at a checkpoint.
            kwargs: More settings at https://pdf2docx.transmute.sh/reference/
        '''
        with Converter(pdf_file, password) as cv:
            _convert(cv, docx_file, start, end, pages, batch_size, **kwargs)


    @staticmethod
    def inspect(pdf_file: PathInput, password: str | None = None, start: int | None = None,
                end: int | None = None, pages: PageSelection | None = None,
                zero_based_index: bool = True, timeout: float | None = None):
        """Print JSON describing the PDF pages without writing any files.

        Args:
            pdf_file: PDF filename to read.
            password: Password for encrypted PDFs.
            start: First page to inspect.
            end: Stop before this page.
            pages: Specific pages, e.g. --pages=0,2.
            zero_based_index: Set to False for one-based inputs. Output stays zero-based.
            timeout: Stop after this many seconds at a checkpoint.
        """
        start, end, pages = selection(start, end, pages, zero_based_index)
        with Converter(pdf_file, password) as cv:
            report = cv.inspect(start, end, pages, timeout=timeout)
        print(json.dumps(report, indent=2))

    @staticmethod
    def compare(pdf_file: PathInput, rendered_pdf: PathInput, password: str | None = None,
                rendered_password: str | None = None, start: int | None = None,
                end: int | None = None, pages: PageSelection | None = None,
                zero_based_index: bool = True, timeout: float | None = None):
        """Print JSON comparing a PDF against the PDF exported from Word.

        Source selection follows inspect. Pages in the second file are paired
        in order from its first page. Export the DOCX with your chosen renderer.
        """
        start, end, pages = selection(start, end, pages, zero_based_index)
        with Converter(pdf_file, password) as cv:
            report = cv.compare(rendered_pdf, start, end, pages,
                                rendered_password=rendered_password, timeout=timeout)
        print(json.dumps(report, indent=2))

    @staticmethod
    def debug(pdf_file: PathInput, password: str | None = None, page: int | None = None,
              docx_file: DocumentOutput | None = None, debug_pdf: PathInput | None = None,
              layout_file: PathInput | None = None, **kwargs):
        '''Convert one PDF page and plot layout information for debugging.

        Args:
            pdf_file (str) : PDF filename to read from.
            password (str): Password for encrypted pdf. Default to None if not encrypted.
            page (int, optional): Page index to convert.
            docx_file (str, optional): docx filename to write to.
            debug_pdf (str, optional): Filename for new pdf storing layout information.
                Defaults to the source name prefixed with debug_.
            layout_file (str, optional): Filename for new json file storing parsed layout data.
                Defaults to layout.json beside the source PDF.
            kwargs (dict)  : Configuration parameters.
        '''
        page, _, _ = selection(page, None, None, kwargs.pop("zero_based_index", True))

        with Converter(pdf_file, password) as cv:
            cv.debug_page(page, docx_file, debug_pdf, layout_file, **kwargs)


    @staticmethod
    def table(pdf_file: PathInput, password: str | None = None, start: int | None = None,
              end: int | None = None, pages: PageSelection | None = None,
              csv: str | Path | None = None, **kwargs):
        '''Extract tables from PDF pages or write them to a CSV file.

        Args:
            pdf_file (str) : PDF filename to read from.
            password (str): Password for encrypted pdf. Default to None if not encrypted.
            start (int, optional): First page to process. Defaults to the first page.
            end (int, optional): Stop before this index. Omit to include the last page.
            pages (list, optional): Range of pages, e.g. --pages=1,3,5. Defaults to None.
            csv (str, optional): Write all tables to this UTF-8 CSV file.
            join_tables (bool, optional): Join aligned ruled tables across consecutive pages.
            include_metadata (bool, optional): Return page, bounds, kind and title with rows.
                Use without --csv.
            timeout (float, optional): Stop after this many seconds at a checkpoint.
        '''
        start, end, pages = selection(start, end, pages, kwargs.pop("zero_based_index", True))

        with Converter(pdf_file, password) as cv:
            if csv is None:
                return cv.extract_tables(start, end, pages, **kwargs)
            if not isinstance(csv, (str, Path)) or not csv:
                raise ValueError("--csv requires an output path")
            count = cv.export_tables_csv(csv, start=start, end=end, pages=pages, **kwargs)
            logger.info("Wrote %d table(s) to %s", count, csv)


    @staticmethod
    def gui():
        """Open the desktop converter. Requires Tk and a graphical display."""
        try:
            from tkinter import TclError
        except ImportError as exc:
            raise ConversionException(
                "The desktop converter needs Tk. Install Tk for this Python or use pdf2docx convert."
            ) from exc

        from .gui.App import App
        try:
            app = App()
        except TclError as exc:
            raise ConversionException(
                "Tk could not open a window. Check your display or use pdf2docx convert."
            ) from exc
        app.mainloop()


def _convert(cv, output, start=None, end=None, pages=None, batch_size=None, **kwargs):
    if batch_size is not None and output is None:
        output = Path(cv.filename_pdf).with_suffix(".docx")
    output = absolute_output(output)
    start, end, pages = selection(start, end, pages, kwargs.pop("zero_based_index", True))

    if batch_size is None:
        if "clear_mupdf_cache" in kwargs:
            raise ValueError("clear_mupdf_cache requires batch_size")
        cv.convert(output, start, end, pages, **kwargs)
    else:
        cv.convert_batched(output, batch_size=batch_size, start=start,
                           end=end, pages=pages, **kwargs)


@wraps(PDF2DOCX.convert)
def parse(pdf_file, docx_file=None, password=None, *args, **kwargs):
    with Converter(pdf_file, password) as cv:
        _convert(cv, docx_file, *args, **kwargs)


def _command(action):
    """Translate expected failures only at the command-line boundary."""
    @wraps(action)
    def invoke(*args, **kwargs):
        try:
            return action(*args, **kwargs)
        except (ConversionException, OSError, ValueError, TypeError, IndexError,
                pymupdf.FileDataError, pymupdf.FileNotFoundError) as exc:
            if kwargs.get("raw_exceptions") is True:
                raise
            raise SystemExit(f"[ERROR] {exc}") from None

    # Fire displays None defaults as Optional and would otherwise repeat
    # the union or truncate a Python-only list of stream and path types.
    cli_types = {
        PathInput: str, PathInput | None: str, DocumentOutput | None: str,
        str | Path | None: str, PageSelection | None: list,
        int | None: int, str | None: str, float | None: float,
    }
    spec = signature(action)
    cli_signature = spec.replace(parameters=[
        p.replace(annotation=cli_types.get(p.annotation, p.annotation))
        for p in spec.parameters.values()
    ])
    setattr(invoke, "__signature__", cli_signature)
    return invoke


def main():
    """Run the installed command or python -m pdf2docx."""
    from multiprocessing import freeze_support

    freeze_support()
    args = sys.argv[1:]
    if args in (["--version"], ["-V"]):
        from . import __version__
        print(f"transmute-pdf2docx {__version__}")
        return

    import fire  # type: ignore[import-untyped]
    if sys.stderr is not None:
        logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
    commands = {name: _command(getattr(PDF2DOCX, name)) for name in ("convert", "inspect", "compare", "table", "debug", "gui")}
    # Fire otherwise treats --help as a conversion setting after a filename
    # and exits with an error when required positional arguments are absent.
    if any(flag in args for flag in ("-h", "--help")):
        if args[0] in commands:
            args = [args[0], "--", "--help"]
        elif args[0] in ("-h", "--help"):
            args = ["--", "--help"]
    try:
        fire.Fire(commands, command=args, name="pdf2docx")
    except KeyboardInterrupt:
        raise SystemExit(130) from None


if __name__ == "__main__":
    main()
