'''Entry for ``pdf2docx`` command line.'''
import logging
from functools import wraps
from pathlib import Path
from .converter import Converter
from .selection import selection

logger = logging.getLogger(__name__)


class PDF2DOCX:
    '''Command line interface for ``pdf2docx``.'''

    @staticmethod
    def convert(pdf_file:str,
                docx_file:str=None,
                password:str=None,
                start:int=None,
                end:int=None,
                pages:list=None,
                batch_size:int=None,
                **kwargs):
        '''Convert pdf file to docx file.

        Args:
            pdf_file (str) : PDF filename to read from.
            docx_file (str, optional): docx filename to write to. Defaults to None.
            password (str): Password for encrypted pdf. Default to None if not encrypted.
            start (int, optional): First page to process. Defaults to the first page.
            end (int, optional): Stop before this index. Omit to include the last page.
            pages (list, optional): Range of pages, e.g. --pages=1,3,5. Defaults to None.
            batch_size (int, optional): Process this many pages at a time.
            timeout (float, optional): Stop after this many seconds at a checkpoint.
            kwargs (dict) : Configuration parameters.

        .. note::
            Refer to :py:meth:`~pdf2docx.converter.Converter.convert` for detailed description
            on above arguments.
        '''
        with Converter(pdf_file, password) as cv:
            _convert(cv, docx_file, start, end, pages, batch_size, **kwargs)


    @staticmethod
    def debug(pdf_file:str,
              password:str=None,
              page:int=None,
              docx_file:str=None,
              debug_pdf:str=None,
              layout_file:str='layout.json',
              **kwargs):
        '''Convert one PDF page and plot layout information for debugging.

        Args:
            pdf_file (str) : PDF filename to read from.
            password (str): Password for encrypted pdf. Default to None if not encrypted.
            page (int, optional): Page index to convert.
            docx_file (str, optional): docx filename to write to.
            debug_pdf (str, optional): Filename for new pdf storing layout information.
                Defaults to same name with pdf file.
            layout_file (str, optional): Filename for new json file storing parsed layout data.
                Defaults to ``layout.json``.
            kwargs (dict)  : Configuration parameters.
        '''
        page, _, _ = selection(page, None, None, kwargs.pop("zero_based_index", True))

        # explode exception directly if debug mode
        cv = Converter(pdf_file, password)
        try:
            cv.debug_page(page, docx_file, debug_pdf, layout_file, **kwargs)
        finally:
            cv.close()


    @staticmethod
    def table(pdf_file, password: str = None, start: int = None, end: int = None,
              pages: list = None, csv: str = None, **kwargs):
        '''Extract table content from pdf pages.

        Args:
            pdf_file (str) : PDF filename to read from.
            password (str): Password for encrypted pdf. Default to None if not encrypted.
            start (int, optional): First page to process. Defaults to the first page.
            end (int, optional): Stop before this index. Omit to include the last page.
            pages (list, optional): Range of pages, e.g. --pages=1,3,5. Defaults to None.
            csv (str, optional): Write all tables to this UTF-8 CSV file.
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
        '''Simple user interface.'''
        # import App containing tkinter internally, in case GUI is not supported by some platforms,
        # e.g. Amazon Linux 2
        try:
            from .gui.App import App
        except Exception:
            logger.error('GUI is not supported in current platform.')
        else:
            app = App(title='PDF_2_Docx Converter', width=500, height=600)
            app.mainloop()


def _convert(cv, output, start=None, end=None, pages=None, batch_size=None, **kwargs):
    start, end, pages = selection(start, end, pages, kwargs.pop("zero_based_index", True))

    if batch_size is None:
        cv.convert(output, start, end, pages, **kwargs)
    else:
        destination = output or Path(cv.filename_pdf).with_suffix(".docx")
        cv.convert_batched(destination, batch_size=batch_size, start=start,
                           end=end, pages=pages, **kwargs)


@wraps(PDF2DOCX.convert)
def parse(pdf_file, docx_file=None, password=None, *args, **kwargs):
    with Converter(pdf_file, password) as cv:
        _convert(cv, docx_file, *args, **kwargs)


def main():
    '''Command line entry.'''
    import fire
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
    fire.Fire(PDF2DOCX)


if __name__ == '__main__':
    main()
