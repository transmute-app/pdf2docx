'''PDF to Docx Converter.'''
from io import BytesIO, UnsupportedOperation
import json
import logging
import os
from multiprocessing import Pool, cpu_count
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import AnyStr, IO, Union
from weakref import ref

import pymupdf as fitz
from docx import Document

from .common.docx import staged_file
from .common.share import new_page
from .page.Page import Page
from .page.Pages import Pages

# logging
logging.basicConfig(
    level=logging.INFO, 
    format="[%(levelname)s] %(message)s")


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
        self, pdf_file: str | os.PathLike[str] = None, password: str = None, stream: bytes = None
    ):
        '''Initialize fitz object with given pdf file path.

        Args:
            pdf_file (str or path-like): pdf file path.
            stream   (bytes): pdf file in memory.
            password (str): Password for encrypted pdf. Default to None if not encrypted.
        '''
        # fitz object
        self.filename_pdf = str(Path(pdf_file).absolute()) if pdf_file else None
        self._source_buffer = ref(stream) if isinstance(stream, BytesIO) else None
        self.password = str(password or "")

        if not pdf_file and not stream:
            raise ValueError("Either pdf_file or stream must be given.")

        if stream:
            self._fitz_doc = fitz.Document(stream=stream)

        else:
            self._fitz_doc = fitz.Document(self.filename_pdf)

        # initialize empty pages container
        self._pages = Pages()


    @property
    def fitz_doc(self): return self._fitz_doc    

    @property
    def pages(self): return self._pages


    def __enter__(self):
        return self


    def __exit__(self, exc_type, exc_value, traceback):
        self.close()


    def close(self):
        if not self._fitz_doc.is_closed:
            self._fitz_doc.close()


    @property
    def default_settings(self):
        '''Default parsing parameters.'''
        return {
            'debug'                          : False,  # plot layout if True
            'ocr'                            : 0,      # ocr status: 0 - no ocr; 1 - to do ocr; 2 - ocr-ed pdf
            'ignore_page_error'              : False,  # partial results require explicit opt-in
            'multi_processing'               : False,  # convert pages with multi-processing if True
            'cpu_count'                      : 0,      # working cpu count when convert pages with multi-processing
            'min_section_height'             : 20.0,   # The minimum height of a valid section.
            'connected_border_tolerance'     : 0.5,    # two borders are intersected if the gap lower than this value
            'max_border_width'               : 6.0,    # max border width
            'min_border_clearance'           : 2.0,    # the minimum allowable clearance of two borders
            'float_image_ignorable_gap'      : 5.0,    # float image if the intersection exceeds this value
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
            'clip_image_res_ratio'           : 4.0,    # resolution ratio (to 72dpi) when clipping page image
            'min_svg_gap_dx'                 : 15.0,   # merge adjacent vector graphics if the horizontal gap is less than this value
            'min_svg_gap_dy'                 : 2.0,    # merge adjacent vector graphics if the vertical gap is less than this value
            'min_svg_w'                      : 2.0,    # ignore vector graphics if the bbox width is less than this value
            'min_svg_h'                      : 2.0,    # ignore vector graphics if the bbox height is less than this value
            'extract_stream_table'           : False,  # don't consider stream table when extracting tables
            'parse_lattice_table'            : True,   # whether parse lattice table or not; may destroy the layout if set False
            'parse_stream_table'             : True,   # whether parse stream table or not; may destroy the layout if set False
            'delete_end_line_hyphen'         : False,  # delete hyphen at the end of a line
            'raw_exceptions'                 : False,  # Don't swallow exceptions
            'list_not_table'                 : True,   # Avoid treating bullet list as table.
        }

    # -----------------------------------------------------------------------
    # Parsing process: load -> analyze document -> parse pages -> make docx
    # -----------------------------------------------------------------------

    def parse(self, start:int=0, end:int=None, pages:list=None, **kwargs):
        '''Parse pages in three steps:
        * open PDF file with ``PyMuPDF``
        * analyze whole document, e.g. page section, header/footer and margin
        * parse specified pages, e.g. paragraph, image and table

        Args:
            start (int, optional): First page to process. Defaults to 0, the first page.
            end (int, optional): Last page to process. Defaults to None, the last page.
            pages (list, optional): Range of page indexes to parse. Defaults to None.
            kwargs (dict, optional): Configuration parameters. 
        '''
        return self.load_pages(start, end, pages) \
            .parse_document(**kwargs) \
            .parse_pages(**kwargs)


    def _authenticate(self):
        # encrypted pdf ?
        if self._fitz_doc.needs_pass:
            if not self.password:
                raise ConversionException(f'Require password for {self.filename_pdf}.')

            elif not self._fitz_doc.authenticate(self.password):
                raise ConversionException('Incorrect password.')


    def load_pages(self, start:int=0, end:int=None, pages:list=None):
        '''Step 1 of converting process: open PDF file with ``PyMuPDF``, 
        especially for password encrypted file.
        
        Args:
            start (int, optional): First page to process. Defaults to 0, the first page.
            end (int, optional): Last page to process. Defaults to None, the last page.
            pages (list, optional): Range of page indexes to parse. Defaults to None.
        '''
        logging.info(self._color_output('[1/4] Opening document...'))

        self._authenticate()

        # initialize empty pages
        num = len(self._fitz_doc)
        self._pages.reset([Page(id=i, skip_parsing=True) for i in range(num)])

        # set pages to parse
        page_indexes = self._page_indexes(start, end, pages, num)
        for i in page_indexes:
            self._pages[i].skip_parsing = False

        return self
    

    def parse_document(self, **kwargs):
        '''Step 2 of converting process: analyze whole document, e.g. page section,
        header/footer and margin.'''
        logging.info(self._color_output('[2/4] Analyzing document...'))
        
        self._pages.parse(self.fitz_doc, **kwargs)
        return self

    
    def parse_pages(self, **kwargs):
        '''Step 3 of converting process: parse pages, e.g. paragraph, image and table.'''
        logging.info(self._color_output('[3/4] Parsing pages...'))

        pages = [page for page in self._pages if not page.skip_parsing]
        num_pages = len(pages)
        for i, page in enumerate(pages, start=1):
            pid = page.id + 1
            logging.info('(%d/%d) Page %d', i, num_pages, pid)
            try:
                page.parse(**kwargs)
            except Exception as e:
                if kwargs['raw_exceptions']:
                    raise
                if not kwargs['debug'] and kwargs['ignore_page_error']:
                    logging.error('Ignore page %d due to parsing page error: %s', pid, e)
                else:
                    raise ConversionException(f'Error when parsing page {pid}: {e}')

        return self


    def _check_destinations(self, *outputs):
        """Compare paths, hard links and open files before writing anything."""
        seen = {}
        for index, target in enumerate((self.filename_pdf, *outputs)):
            if target is None:
                continue
            if index and self._source_buffer and target is self._source_buffer():
                raise ValueError("The output must differ from the source PDF")
            try:
                if isinstance(target, (str, bytes, os.PathLike)):
                    info = os.stat(target)
                else:
                    info = os.fstat(target.fileno())
            except FileNotFoundError:
                # Uncreated debug outputs can collide on case-insensitive volumes.
                key = str(Path(os.fsdecode(target)).resolve()).casefold()
            except (AttributeError, UnsupportedOperation):
                continue  # In-memory or sequential writer without a file descriptor.
            else:
                key = (info.st_dev, info.st_ino)
            if key in seen:
                if seen[key] == 0:
                    raise ValueError("The output must differ from the source PDF")
                raise ValueError("Each output must use a different file")
            seen[key] = index


    def _docx_destination(self, output):
        if output is None:
            if not self.filename_pdf:
                raise ConversionException("Please specify a docx file name or a file-like object to write.")
            return Path(self.filename_pdf).with_suffix(".docx")
        if isinstance(output, (str, bytes, os.PathLike)):
            return Path(os.fsdecode(output)).absolute()
        return output


    def make_docx(self, filename_or_stream=None, *, on_progress=None, **kwargs):
        '''Step 4 of converting process: create docx file with converted pages.
        
        Args:
            filename_or_stream (str, file-like): docx file to write.
            kwargs (dict, optional): Configuration parameters.
        '''
        logging.info(self._color_output('[4/4] Creating pages...'))

        # check parsed pages
        parsed_pages = list(filter(
            lambda page: page.finalized, self._pages
        ))
        if not parsed_pages:
            raise ConversionException('No parsed pages. Please parse page first.')

        destination = self._docx_destination(filename_or_stream)
        self._check_destinations(destination)

        # create page by page        
        docx_file = Document() 
        num_pages = len(parsed_pages)
        for i, page in enumerate(parsed_pages, start=1):
            if not page.finalized: continue # ignore unparsed pages
            pid = page.id + 1
            logging.info('(%d/%d) Page %d', i, num_pages, pid)
            try:
                page.make_docx(docx_file)
            except Exception as e:
                if kwargs['raw_exceptions']:
                    raise
                if not kwargs['debug'] and kwargs['ignore_page_error']:
                    logging.error('Ignore page %d due to making page error: %s', pid, e)
                else:
                    raise MakedocxException(f'Error when make page {pid}: {e}')
            if on_progress is not None:
                on_progress(i, num_pages)

        if isinstance(destination, Path):
            with staged_file(destination) as staged:
                docx_file.save(str(staged))
        else:
            # A trailing ZIP directory can hide the new document or corrupt both.
            try:
                position = destination.tell()
                destination.seek(0, os.SEEK_END)
            except (AttributeError, OSError):
                if getattr(destination, "seekable", lambda: False)():
                    raise  # Never guess the position of a seekable stream.
            else:
                end = destination.tell()
                destination.seek(position)
                if position < end:
                    raise ValueError("Use a fresh DOCX stream or seek to the end before writing")
            docx_file.save(destination)


    # -----------------------------------------------------------------------
    # Store / restore parsed results
    # -----------------------------------------------------------------------

    def store(self):
        '''Store parsed pages in dict format.'''
        return {
            'filename': os.path.basename(self.filename_pdf or ""),
            'page_cnt': len(self._pages), # count of all pages
            'pages'   : [page.store() for page in self._pages if page.finalized], # parsed pages only
        }


    def restore(self, data:dict):
        '''Restore pages from parsed results.'''
        # init empty pages if necessary
        if not self._pages:
            num = data.get('page_cnt', 100)
            self._pages.reset([Page(id=i, skip_parsing=True) for i in range(num)])
        
        # restore pages
        for raw_page in data.get('pages', []):
            idx = raw_page.get('id', -1)
            self._pages[idx].restore(raw_page)


    def serialize(self, filename:str):
        '''Write parsed pages to specified JSON file.'''
        self._check_destinations(filename)
        with staged_file(Path(filename).absolute()) as staged:
            self._write_layout(staged)

    def _write_layout(self, path):
        path.write_text(json.dumps(self.store(), indent=4), encoding="utf-8")


    def deserialize(self, filename:str):
        '''Load parsed pages from specified JSON file.'''
        with open(filename, 'r') as f:
            data = json.load(f)
        self.restore(data)


    # -----------------------------------------------------------------------
    # high level methods, e.g. convert, extract table
    # -----------------------------------------------------------------------

    def debug_page(self, i:int, docx_filename:str=None, debug_pdf:str=None, layout_file:str=None, **kwargs):
        '''Parse, create and plot single page for debug purpose.
        
        Args:
            i (int): Page index to convert.
            docx_filename (str): docx filename to write to.
            debug_pdf (str): New pdf file storing layout information. Default to add prefix ``debug_``.
            layout_file (str): New json file storing parsed layout data. Default to ``layout.json``.
        '''
        source = Path(self.filename_pdf)
        word = self._docx_destination(docx_filename)
        plots = Path(debug_pdf).absolute() if debug_pdf else source.with_name(f"debug_{source.name}")
        layout = Path(layout_file).absolute() if layout_file else source.with_name("layout.json")
        self._check_destinations(word, plots, layout)

        with fitz.Document() as debug_doc, staged_file(plots) as pdf, staged_file(layout) as data:
            settings = self.default_settings
            settings.update(kwargs)
            if settings["multi_processing"]:
                raise ConversionException("Debug mode cannot run with multiprocessing")
            progress = settings.pop("on_progress", None)
            settings.update(debug=True, debug_doc=debug_doc)
            self.parse(pages=[i], **settings)
            if not len(debug_doc):
                page = self._pages[i]
                new_page(debug_doc, page.width, page.height, "Empty page")
            debug_doc.save(str(pdf))
            self._write_layout(data)
            self.make_docx(word, on_progress=progress, **settings)

    def convert(self, docx_filename: Union[str, IO[AnyStr]] = None, start: int = 0, end: int = None, pages: list = None,
                *, on_progress=None, **kwargs):
        """Convert specified PDF pages to docx file.

        Args:
            docx_filename (str, file-like, optional): docx file to write. Defaults to None.
            on_progress (callable, optional): Called with (completed, total) after
                each page render attempt in the parent process, before saving.
            start (int, optional): First page to process. Defaults to 0, the first page.
            end (int, optional): Last page to process. Defaults to None, the last page.
            pages (list, optional): Range of page indexes. Defaults to None.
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
            Multi-processing works only for continuous pages specified by ``start`` and ``end`` only.
        """
        t0 = perf_counter()
        logging.info('Start to convert %s', self.filename_pdf)
        settings = self.default_settings
        settings.update(kwargs)

        # input check
        if pages is not None and settings['multi_processing']:
            raise ConversionException('Multi-processing works for continuous pages '
                                    'specified by "start" and "end" only.')
        
        # convert page by page
        if settings['multi_processing']:
            self._convert_with_multi_processing(docx_filename, start, end, on_progress=on_progress, **settings)
        else:
            self.parse(start, end, pages, **settings).make_docx(docx_filename, on_progress=on_progress, **settings)

        logging.info('Terminated in %.2fs.', perf_counter()-t0)        


    def convert_batched(self, output, *, batch_size: int = 10, start=0, end=None,
                        pages=None, on_progress=None, **kwargs):
        """Write selected pages to a path, releasing layouts between batches.

        Page selection follows convert(): pages takes priority over the
        half-open start/end range. Layout settings override default_settings.

        Image data is staged next to the destination. The DOCX structure remains
        in memory. Any page error aborts conversion and leaves the destination
        untouched. This method does not populate the parsed pages collection.
        on_progress(completed, total) runs after each page, before saving.
        """
        from .batches import convert_batches

        if type(batch_size) is not int or batch_size < 1:
            raise ValueError("batch_size must be a positive integer")
        destination = Path(output).absolute()
        self._check_destinations(destination)
        self._authenticate()
        options = self.default_settings
        unknown = kwargs.keys() - options.keys()
        if unknown:
            raise TypeError(f"Unknown conversion settings: {', '.join(sorted(unknown))}")
        if kwargs.get("multi_processing") or kwargs.get("debug") or kwargs.get("cpu_count"):
            raise ValueError("Batched conversion does not support multiprocessing or debug mode")
        options.update(kwargs)

        count = len(self.fitz_doc)
        indexes = self._page_indexes(start, end, pages, count)
        if pages is not None:
            # As in load_pages(), normalize negative indexes and render each
            # selected page once in document order. Keep continuous ranges lazy.
            indexes = sorted({range(count)[index] for index in indexes})
        if not indexes:
            raise ConversionException("No pages selected.")
        convert_batches(self.fitz_doc, destination, batch_size, options, indexes, on_progress)


    def extract_tables(self, start:int=0, end:int=None, pages:list=None, **kwargs):
        '''Extract table contents from specified PDF pages.

        Args:
            start (int, optional): First page to process. Defaults to 0, the first page.
            end (int, optional): Last page to process. Defaults to None, the last page.
            pages (list, optional): Range of page indexes. Defaults to None.
            kwargs (dict, optional): Configuration parameters. Defaults to None.
        
        Returns:
            list: A list of parsed table content.
        '''
        # parsing pages first
        settings = self.default_settings
        settings.update(kwargs)
        self.parse(start, end, pages, **settings)

        # get parsed tables
        tables = []
        for page in self._pages:
            if page.finalized: tables.extend(page.extract_tables(**settings))

        return tables

    
    def _convert_with_multi_processing(self, docx_filename, start, end, *, on_progress, **kwargs):
        '''Parse and create pages based on page indexes with multi-processing.

        Reference:

            https://pymupdf.readthedocs.io/en/latest/faq.html#multiprocessing
        '''
        # make vectors of arguments for the processes
        cpu = min(kwargs['cpu_count'], cpu_count()) if kwargs['cpu_count'] else cpu_count()        
        with TemporaryDirectory(prefix="pdf2docx-") as scratch:
            filenames = [os.path.join(scratch, f"pages-{i}.json") for i in range(cpu)]
            vectors = [
                (i, cpu, start, end, self.filename_pdf, self.password, kwargs, filename)
                for i, filename in enumerate(filenames)
            ]
            with Pool(processes=cpu) as pool:
                pool.map(self._parse_pages_per_cpu, vectors, 1)

            # Preserve document order regardless of when each worker finishes.
            self._pages.reset()
            for filename in filenames:
                self.deserialize(filename)

        # create docx file
        self.make_docx(docx_filename, on_progress=on_progress, **kwargs)


    @staticmethod
    def _parse_pages_per_cpu(vector):
        '''Render a page range of a document.
        
        Args:
            vector (list): A list containing required parameters.
                * 0  : segment number for current process                
                * 1  : count of CPUs
                * 2,3: whole pages range to process
                * 4  : pdf filename
                * 5  : password for encrypted pdf
                * 6  : configuration parameters
                * 7  : json filename storing parsed results
        '''        
        # recreate the arguments
        idx, cpu, s, e, pdf_filename, password, kwargs, json_filename = vector

        # open pdf to get page count: all pages are marked to parse temporarily 
        # since don't know which pages to parse for this moment
        cv = Converter(pdf_filename, password)
        cv.load_pages()

        # the specified pages to process
        all_indexes = cv._page_indexes(s, e, None, len(cv.fitz_doc))
        num_pages = len(all_indexes)

        # page segment processed by this cpu
        m = int(num_pages/cpu)
        n = num_pages % cpu
        seg_size = m + int(idx<n)
        seg_from = (m+1)*idx + min(n-idx, 0)
        seg_to = min(seg_from + seg_size, num_pages)
        page_indexes = [all_indexes[i] for i in range(seg_from, seg_to)]

        # now, mark the right pages
        for page in cv.pages: page.skip_parsing = True
        for i in page_indexes: 
            cv.pages[i].skip_parsing = False

        # parse pages and serialize data for further processing
        cv.parse_document(**kwargs) \
            .parse_pages(**kwargs) \
            .serialize(json_filename)
        cv.close()


    @staticmethod
    def _page_indexes(start, end, pages, pdf_len):
        '''Parsing arguments.'''
        if pages is not None:
            indexes = [int(x) for x in pages]
        else:
            end = pdf_len if end is None else end
            s = slice(int(start), int(end))
            indexes = range(pdf_len)[s]
        
        return indexes

    
    @staticmethod
    def _color_output(msg): return f'\033[1;36m{msg}\033[0m'


class ConversionException(Exception): 
    pass

class MakedocxException(ConversionException): 
    pass
