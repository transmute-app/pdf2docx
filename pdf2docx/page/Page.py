# -*- coding: utf-8 -*-

'''Page object parsed with PDF raw dict.

In addition to base structure described in :py:class:`~pdf2docx.page.RawPage`, 
some new features, e.g. sections, table block, are also included. 
Page elements structure:

* :py:class:`~pdf2docx.page.Page` >> :py:class:`~pdf2docx.layout.Section` >> :py:class:`~pdf2docx.layout.Column`  
    * :py:class:`~pdf2docx.layout.Blocks`
        * :py:class:`~pdf2docx.text.TextBlock` >> 
          :py:class:`~pdf2docx.text.Line` >> 
          :py:class:`~pdf2docx.text.TextSpan` / :py:class:`~pdf2docx.image.ImageSpan` >>
          :py:class:`~pdf2docx.text.Char`
        * :py:class:`~pdf2docx.table.TableBlock` >>
          :py:class:`~pdf2docx.table.Row` >> 
          :py:class:`~pdf2docx.table.Cell`
            * :py:class:`~pdf2docx.layout.Blocks`
            * :py:class:`~pdf2docx.shape.Shapes`
    * :py:class:`~pdf2docx.shape.Shapes`
        * :py:class:`~pdf2docx.shape.Shape.Stroke`
        * :py:class:`~pdf2docx.shape.Shape.Fill`
        * :py:class:`~pdf2docx.shape.Shape.Hyperlink`

::

    {
        "id": 0, # page index
        "width" : w,
        "height": h,
        "margin": [left, right, top, bottom],
        "sections": [{
            ... # section properties
        }, ...],
        "floats": [{
            ... # floating picture
        }, ...]
    }

'''

from typing import Any, Literal, overload

from docx.shared import Pt
from ..api_types import TableRows, _TableFilter
from ..settings import conversion_settings, default_settings, layout_settings
from ..table.extract import ExtractedTable, describe_table, selected_tables
from docx.enum.section import WD_SECTION
from ..common import constants
from ..common.Block import Block
from ..common.Collection import BaseCollection
from ..common.share import debug_plot
from ..common.docx import (add_margin_label, add_section, current_section, record_page_start, set_line_numbering,
                           set_columns)
from ..text.Line import Line
from .BasePage import BasePage
from .running_docx import write_running_text
from ..layout.Sections import Sections
from ..image.ImageBlock import ImageBlock


class Page(BasePage):
    '''Object representing the whole page, e.g. margins, sections.'''

    def __init__(self, id: int = -1,
                        skip_parsing: bool = True,
                        width: float = 0.0,
                        height: float = 0.0,
                        header: str | None = None,
                        footer: str | None = None,
                        margin: tuple | None = None,
                        sections: Sections | None = None,
                        float_images: BaseCollection | None = None) -> None:
        '''Initialize page layout.

        Args:
            id (int, optional): Page index. Defaults to -1.
            skip_parsing (bool, optional): Don't parse page if True. Defaults to True.
            width (float, optional): Page width. Defaults to 0.0.
            height (float, optional): Page height. Defaults to 0.0.
            header (str, optional): Page header. Defaults to None.
            footer (str, optional): Page footer. Defaults to None.
            margin (tuple, optional): Page margin. Defaults to None.
            sections (Sections, optional): Page contents. Defaults to None.
            float_images (BaseCollection, optional): Float images on this page. Defaults to None.
        ''' 
        # page index
        self.id: int = id
        self.skip_parsing: bool = skip_parsing
        self.failed: bool = False

        # page size and margin
        super().__init__(width=width, height=height, margin=margin)

        # flow structure: 
        # Section -> Column -> Blocks -> TextBlock/TableBlock
        # TableBlock -> Row -> Cell -> Blocks
        self.sections = sections or Sections(parent=self)

        # page header, footer
        self.header = header or ''
        self.footer = footer or ''
        
        # floating images are separate node under page
        self.float_images = float_images or BaseCollection()
        self.margin_labels: list[Line] = []
        self.line_number_start: int | None = None
        self.running: dict[str, list[Line]] = {}
        self.running_rules: dict[str, dict[str, float | int | bool]] = {}

        self._finalized = False


    @property
    def finalized(self) -> bool: return self._finalized


    def store(self) -> dict[str, Any]:
        '''Store parsed layout in dict format.'''
        res = {
            'id'      : self.id,
            'width'   : self.width,
            'height'  : self.height,
            'margin'  : self.margin,
            'sections': self.sections.store(),
            'header'  : self.header,
            'footer'  : self.footer,
            'floats'  : self.float_images.store()
        }
        if self.line_number_start is not None:
            res["line_number_start"] = self.line_number_start
        if self.running_rules:
            res["running_rules"] = {key: value.copy() for key, value in self.running_rules.items()}
        if self.running:
            res["running"] = {role: [line.store() for line in row]
                              for role, row in self.running.items()}
        if self.margin_labels:
            res["margin_labels"] = [line.store() for line in self.margin_labels]
        return res


    def restore(self, data: dict[str, Any]) -> "Page":
        '''Restore Layout from parsed results.'''
        # page id
        self.id = data.get('id', -1)

        # page width/height
        self.width = data.get('width', 0.0)
        self.height = data.get('height', 0.0)
        self.margin = data.get('margin', (0,) * 4)
        
        # parsed layout
        self.sections.restore(data.get('sections', []))
        self.header = data.get('header', '')
        self.footer = data.get('footer', '')

        # float images
        self._restore_float_images(data.get('floats', []))
        self.running_rules = {key: value.copy()
                              for key, value in data.get("running_rules", {}).items()}
        self.running = {role: [Line(line) for line in row]
                        for role, row in data.get("running", {}).items()
                        if role in ("header", "footer")}
        self.line_number_start = data.get("line_number_start")
        self.margin_labels = [Line(line) for line in data.get("margin_labels", [])]

        # Older snapshots used one-inch margins even when they overlapped
        # on blank labels. Keep custom margins and positioned content intact.
        if (min(self.width, self.height) <= 2 * constants.ITP
                and tuple(self.margin) == (constants.ITP,) * 4
                and not (self.sections or self.float_images or self.margin_labels or self.running)):
            self.margin = self._blank_margin()

        # Suppose layout is finalized when restored; otherwise, set False explicitly
        # out of this method.
        self._finalized = True

        return self


    @debug_plot('Final Layout')
    def parse(self, **settings):
        '''Parse page layout.'''
        self.sections.parse(**layout_settings(settings))
        if settings.get("_compact"):
            for row in (self.margin_labels, *self.running.values()):
                for line in row:
                    for span in line.spans:
                        span.compact()
        self._finalized = True
        return self.sections # for debug plot


    @overload
    def extract_tables(self, *, include_metadata: Literal[False] = False,
                       extract_stream_table: bool = False) -> list[TableRows]: ...

    @overload
    def extract_tables(self, *, include_metadata: Literal[True],
                       extract_stream_table: bool = False) -> list[ExtractedTable]: ...

    @overload
    def extract_tables(self, *, include_metadata: bool,
                       extract_stream_table: bool = False) -> list[TableRows] | list[ExtractedTable]: ...

    def extract_tables(self, *, include_metadata: bool = False, extract_stream_table: bool = False, **settings):
        """Extract the outermost matching tables in reading order from a parsed or restored page."""
        if settings:
            # Older callers may still unpack the entire defaults dictionary.
            conversion_settings(default_settings(), settings, "Page.extract_tables", _TableFilter)
        if not isinstance(include_metadata, bool):
            raise TypeError("include_metadata must be a boolean")
        if not isinstance(extract_stream_table, bool):
            raise TypeError("extract_stream_table must be a boolean")
        tables = []
        previous: list[Block] = []
        for section in self.sections:
            for column in section:
                for blocks, index in selected_tables(column.blocks, extract_stream_table):
                    if include_metadata:
                        context = previous if blocks is column.blocks else ()
                        tables.append(describe_table(self.id, blocks, index, context))
                    else:
                        tables.append(blocks[index].text)
            if include_metadata:
                previous = [b for column in section for b in column.blocks[-2:]]
        return tables


    def make_docx(self, doc):
        '''Set page size, margin, and create page. 

        .. note::
            Before running this method, the page layout must be either parsed from source 
            page or restored from parsed data.
        
        Args:
            doc (Document): ``python-docx`` document object
        '''
        # new page
        section = current_section(doc)
        if section._sectPr.getprevious() is not None:
            section = add_section(doc, WD_SECTION.NEW_PAGE)

        # New Word sections inherit the previous page's columns. Reset the
        # initial page section even when it is blank or starts with a spacer.
        set_columns(section, [self.width])
        set_line_numbering(doc, section, self.line_number_start)

        # page size
        section.page_width  = Pt(self.width)
        section.page_height = Pt(self.height)

        # page margin
        left,right,top,bottom = self.margin
        section.left_margin = Pt(left)
        section.right_margin = Pt(right)
        section.top_margin = Pt(top)
        section.bottom_margin = Pt(bottom)

        if self.running or getattr(doc.part, "_pdf2docx_running", None):
            write_running_text(self, doc, section)

        for line in self.margin_labels:
            add_margin_label(doc, line, self.height)

        # create flow layout: sections
        record_page_start(doc, self.id)
        self.sections.make_docx(doc)
        # Keep a leading blank page when the next page starts a new section.
        if not self.sections and section._sectPr.getprevious() is None:
            doc.add_paragraph()

 
    def _restore_float_images(self, raws:list):
        '''Restore float images.'''
        self.float_images.reset()
        for raw in raws:
            image = ImageBlock(raw)
            image.set_float_image_block()
            self.float_images.append(image)
