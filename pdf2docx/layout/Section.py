# -*- coding: utf-8 -*-

'''Section of Page.

In most cases, one section per page. But in case multi-columns page, sections are used 
to distinguish these different layouts.

.. note::
    Sections can contain one, two or three columns.

::

    {
        'bbox': (x0,y0,x1,y1)
        'num_cols': 1,
        'space': 0,
        'columns': [{
            ... # column properties
        }, ...]
    }
'''

from docx.enum.text import WD_BREAK
from docx.shared import Pt
from ..common.constants import MIN_LINE_SPACING
from ..common.docx import current_section, reset_paragraph_format, set_columns
from ..common.Collection import BaseCollection
from ..common.share import rect_coords
from .Column import Column


class Section(BaseCollection):
    
    def __init__(self, space: int = 0, columns: list | None = None, parent=None):
        """Initialize Section instance.

        Args:
            space (int, optional): Space between adjacent columns. Defaults to 0.
            columns (list, optional): A list of Column instances. Defaults to None.
            parent (Sections, optional): Parent element. Defaults to None.
        """
        self.separator = False
        self.space = space
        self.before_space = 0.0
        super().__init__(columns, parent)
    

    @property
    def num_cols(self): return len(self)


    def store(self):
        '''Store parsed section layout in dict format.'''
        return {
            'bbox'   : rect_coords(self.bbox),
            'num_cols'   : self.num_cols,
            'separator'  : self.separator,
            'space'  : self.space,
            'before_space'  : self.before_space,
            'columns': super().store()
        }
    

    def restore(self, raw:dict):
        '''Restore section from source dict.'''
        # bbox is maintained automatically based on columns
        self.separator = raw.get('separator', False)
        self.space = raw.get('space', 0)   # space between adjacent columns
        self.before_space = raw.get('before_space', 0)   # space between adjacent columns

        # get each column
        for raw_col in raw.get('columns', []):
            column = Column().restore(raw_col)
            self.append(column)

        return self


    def parse(self, **settings):
        '''Parse section layout.'''
        for column in self: column.parse(**settings)        
        return self
    

    def make_docx(self, doc):
        '''Create section in docx. 

        Args:
            doc (Document): ``python-docx`` document object
        '''
        # set section column
        section = current_section(doc)
        width_list = [c.bbox[2]-c.bbox[0] for c in self]
        set_columns(section, width_list, self.space, separator=self.separator)

        # A section with start type nextColumn becomes a new page in
        # LibreOffice. A column break stays inside the same Word section.
        for index, column in enumerate(self):
            if index:
                p = doc.add_paragraph()
                reset_paragraph_format(p, line_spacing=Pt(MIN_LINE_SPACING))
                p.add_run().add_break(WD_BREAK.COLUMN)
            column.make_docx(doc)
