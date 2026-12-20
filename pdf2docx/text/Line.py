# -*- coding: utf-8 -*-

'''
Text Line objects based on PDF raw dict extracted with ``PyMuPDF``.

Data structure of line in text block referring to this
`link <https://pymupdf.readthedocs.io/en/latest/textpage.html>`_::

    {
        'bbox': (x0,y0,x1,y1),
        'wmode': m,
        'dir': [x,y],
        'spans': [ spans ]
    }
'''

from collections.abc import Iterable
from unicodedata import bidirectional

from pymupdf import Point, Rect

from .TextSpan import TextSpan
from ..common.Element import Element
from ..common.share import TextDirection, is_list_item
from .Spans import Spans
from ..image.ImageSpan import ImageSpan


class Line(Element):
    '''Object representing a line in text block.'''
    def __init__(self, raw: dict | None = None):
        if raw is None: raw = {}

        # Temporary outline match while grouping lines into paragraphs.
        self.heading = None

        # writing mode
        self.wmode = raw.get('wmode', 0) 

        # update writing direction to rotated page CS
        if 'dir' in raw:
            self.dir = list(Point(raw['dir'])*Line.pure_rotation_matrix())
        else:
            self.dir = [1.0, 0.0] # left -> right by default

        # line break
        self.recognized = raw.get("recognized", False)
        self.tab_leader = raw.get("tab_leader", False)
        self.line_break = raw.get('line_break', 0) # don't break line by default
        self.tab_stop = raw.get('tab_stop', 0) # no TAB stop before the line by default
        
        # Recalculate bounds from spans without mutating the input layout.
        super().__init__()

        # collect spans
        self.spans = Spans(parent=self).restore(raw.get('spans', []))        

    
    @property
    def text(self):
        '''Joining span text. Note image is translated to a placeholder ``<image>``.'''
        spans_text = [span.text for span in self.spans]
        return ''.join(spans_text)


    @property
    def raw_text(self):
        '''Joining span text with image ignored.'''
        spans_text = [span.text for span in self.spans if isinstance(span, TextSpan)]
        return ''.join(spans_text)


    @property
    def first_strong_direction(self):
        """Return the first strong character direction, ignoring numbers and punctuation."""
        for span in self.spans:
            if isinstance(span, TextSpan):
                for char in span.text:
                    direction = bidirectional(char)
                    if direction in ("R", "AL"):
                        return "rtl"
                    if direction == "L":
                        return "ltr"
        return None

    @property
    def white_space_only(self):
        '''If this line contains only white space or not. If True, this line is safe to be removed.'''
        for span in self.spans:
            if not isinstance(span, TextSpan): return False
            if span.text.strip(): return False
        return True


    @property
    def image_spans(self):
        '''Get image spans in this Line.'''
        return list(filter(
            lambda span: isinstance(span, ImageSpan), self.spans
        ))


    @property
    def text_direction(self):
        '''Get the displayed horizontal or vertical writing direction.

        Returns:
            TextDirection: Text direction of this line.
        '''
        if self.dir[0] == 1.0:
            return TextDirection.LEFT_RIGHT
        elif self.dir[1] == -1.0:
            return TextDirection.BOTTOM_TOP
        elif self.dir[1] == 1.0:
            return TextDirection.TOP_BOTTOM
        else:
            return TextDirection.IGNORE


    def strip(self):
        '''Remove redundant blanks at the begin/end span.'''
        return self.spans.strip()



    def store(self):
        res = super().store()
        if self.tab_leader:
            res["tab_leader"] = True
        res.update({
            'wmode'     : self.wmode,
            'dir'       : self.dir,
            'line_break': self.line_break,
            'tab_stop'  : self.tab_stop,
            'spans'     : [
                span.store() for span in self.spans
            ]
        })

        return res


    def add(self, span_or_list):
        '''Add span list to current Line.
        
        Args:
            span_or_list (Span, Iterable): TextSpan or TextSpan list to add.
        '''
        if isinstance(span_or_list, Iterable):
            for span in span_or_list:
                self.add_span(span)
        else:
            self.add_span(span_or_list)


    def add_span(self, span:Element):
        '''Add span to current Line.'''
        self.spans.append(span)


    def intersects(self, rect):
        '''Create new Line object with spans contained in given bbox.
        
        Args:
            rect (fitz.Rect): Target bbox.
        
        Returns:
            Line: The created Line instance.
        '''
        # add line directly if fully contained in bbox
        if rect.contains(self.bbox):
            return self.copy()
        
        # new line with same text attributes
        line = Line({'wmode': self.wmode})
        line.dir = self.dir # update line direction relative to final CS

        # further check spans in line        
        for span in self.spans:
            contained_span = span.intersects(rect)
            line.add(contained_span)

        return line


    def _fill_gap(self, value: "Line") -> bool:
        """Place separately painted text in an interior blank, preserving span styles."""
        if self.text_direction != value.text_direction:
            return False
        start, end, sign = self.inline_axis
        if (sign * (value.bbox[start] - self.bbox[start]) <= 0
                or sign * (self.bbox[end] - value.bbox[end]) <= 0):
            return False
        if any(line.image_spans or line.first_strong_direction == "rtl" for line in (self, value)):
            return False

        # Split at glyph boundaries, never at string offsets. A date separator
        # and an entire form field can each be painted into a run of spaces.
        leading, trailing = Rect(self.bbox), Rect(self.bbox)
        leading[end] = value.bbox[start]
        trailing[start] = value.bbox[end]
        before, after = self.intersects(leading), self.intersects(trailing)
        if before.white_space_only or after.white_space_only:
            return False
        if "".join((before.raw_text + after.raw_text).split()) != "".join(self.raw_text.split()):
            return False  # The new text would overwrite visible glyphs.
        self.spans.reset([*before.spans, *value.spans, *after.spans])
        return True


    def make_docx(self, p, *, rtl_paragraph=False):
        '''Create docx line, i.e. a run in ``python-docx``.'''
        # tab stop before this line to ensure horizontal position
        # Note it might need more than one tabs if multi-tabs are set for current paragraph
        if self.tab_stop: 
            for _ in range(self.tab_stop): p.add_run().add_tab()

        # create span -> run in paragraph
        for span in self.spans:
            if rtl_paragraph and isinstance(span, TextSpan):
                span.make_docx(p, rtl_paragraph=True)
            else:
                span.make_docx(p)

        # line break
        if self.line_break: p.add_run('\n')


def bullet_row(row):
    """Recognize an isolated bullet followed by nearby text on the same line."""
    if len(row) != 2 or not all(isinstance(item, Line) for item in row):
        return False
    marker, body = sorted(row, key=lambda item: item.bbox.x0)
    if not marker.is_horizontal_text or not body.is_horizontal_text:
        return False
    # Plain digits are common in real table columns.
    if not is_list_item(marker.text.strip(), numbers=False) or body.image_spans or not body.raw_text.strip():
        return False
    gap = body.bbox.x0 - marker.bbox.x1
    return 0 <= gap <= 3 * marker.bbox.height and marker.in_same_row(body)
