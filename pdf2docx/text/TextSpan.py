'''Text Span object based on PDF raw dict extracted with ``PyMuPDF``.

Data structure for Span refer to
this `link <https://pymupdf.readthedocs.io/en/latest/textpage.html>`_::

    {
        # raw dict
        ---------------------------
        'bbox': (x0,y0,x1,y1),
        'color': sRGB
        'font': fontname,
        'size': fontsize,
        'flags': fontflags,
        'chars': [ chars ],

        # added dict
        ----------------------------
        'text': text,
        'style': [
            {
                'type': int,
                'color': int,
                'uri': str    # for hyperlink
            },
            ...
        ]
    }
'''

from unicodedata import bidirectional

import pymupdf as fitz
from docx.shared import Pt, RGBColor
from docx.oxml.ns import qn
from .Char import Char
from ..common.Element import Element
from ..common.share import (RectType, rgb_value, rgb_component, rgb24, decode)
from ..common import constants
from ..common import docx
from ..shape.Shape import Hyperlink, Shape


class TextSpan(Element):
    '''Object representing text span.'''
    def __init__(self, raw: dict | None = None):
        raw = raw or {}
        self.color = rgb24(raw.get('color', 0))
        self.flags = raw.get('flags', 0)

        # filter empty chars
        chars = [Char(c) for c in raw.get('chars', [])] # type: list[Char]
        # ignore replacement character, see issue#256
        self.chars = [char for char in chars if char.c not in ('', '\ufffd')]
        self.text = raw.get('text', '')  # restored layouts have text instead of chars

        # font metrics
        # line_height is the standard single line height used in relative line spacing,
        # while exact line spacing is used when line_height==-1 by default.
        self.font = constants.xml_text(decode(raw.get('font', ''))) # in case unicode in font name
        self.size = raw.get('size', 12.0)
        self.text_scale = raw.get('text_scale', 1.0)
        self.ascender = raw.get('ascender', 1.0)
        self.descender = raw.get('descender', 0.0)
        self.line_height = raw.get('line_height', -1)  # not an original key

        # introduced attributes
        # a list of dict: { 'type': int, 'color': int }
        self.style = raw.get('style', [])

        # Character spacing in points, including positioning from PDF Tc/TJ.
        self.char_spacing = raw.get('char_spacing', 0.0)
        self.baseline_shift = raw.get('baseline_shift', 0.0)

        # init text span element
        super().__init__(raw)

        # in rare case, the font is unamed, so change font and update bbox accordingly
        if self.chars and 'UNNAMED' in self.font.upper():
            self._change_font_and_update_bbox(constants.DEFAULT_FONT_NAME)


    @property
    def text(self):
        '''Get span text. Note joining chars is in a higher priority.'''
        return ''.join([char.c for char in self.chars]) if self.chars else self._text

    @text.setter
    def text(self, value):
        '''Set span text directly in case no chars are stores, e.g. restored from json.'''
        self._text = constants.xml_text(value)

    def compact(self):
        """Retain the same text and geometry as a serialized span after layout."""
        if self.chars:
            self._text = self.text
            self.chars = []

    def cal_bbox(self):
        '''Calculate bbox based on contained instances.'''
        bbox = fitz.Rect()
        for char in self.chars: bbox |= char.bbox
        return bbox

    @property
    def is_valid_line_height(self): return self.line_height!=-1


    def _change_font_and_update_bbox(self, font_name:str):
        '''Set new font, and update font size, span/char bbox accordingly.

        It's generally used for span with unnamed fonts.
        See this `issue <https://github.com/pymupdf/PyMuPDF/issues/642>`_.

        In corner case, where the PDF file containing unnamed and not embedded fonts, the span bbox
        extracted from ``PyMuPDF`` is not correct. ``PyMuPDF`` provides feature to replace these
        unnamed fonts with specified fonts, then extract correct bbox from the updated PDF. Since we
        care less about the original PDF itself but its layout, the idea here is to set a default
        font for text spans with unnamed fonts, and estimate the updated bbox with method from
        ``fitz.TextWriter``.

        Args:
            font_name (str): Font name.
        '''
        # set new font property
        self.font = font_name

        # compute text length under new font with that size
        font = fitz.Font(font_name)
        new_length = font.text_length(self.text, fontsize=self.size)
        if new_length > self.bbox.width:
            self.size *= self.bbox.width / new_length

        # estimate occupied rect when added with TextWriter
        tw = fitz.TextWriter((0, 0, self.bbox.x1, self.bbox.y1))
        rect, _ = tw.append(
            self.chars[0].origin, # the bottom left point of the first character
            self.text,
            font=font,
            fontsize=self.size
        )

        # update span bbox
        # - x-direction: use original horizontal range
        # - y-direction: centerline defined by estimated vertical range, and height by font size
        buff = (rect.height-self.size)/2.0
        y0 = rect.y0 + buff
        y1 = rect.y1 - buff
        self.update_bbox((self.bbox.x0, y0, self.bbox.x1, y1))

        # update contained char bbox
        for char in self.chars:
            char.update_bbox((char.bbox.x0, y0, char.bbox.x1, y1))


    def add(self, char:Char):
        '''Add char and update bbox accordingly.'''
        self.chars.append(char)
        self.union_bbox(char)


    def lstrip(self):
        '''Remove blanks at the left side, but keep one blank.'''
        original_text = self.text
        if not original_text.startswith(' '*2): return False

        # keep one blank
        num_blanks = len(original_text) - len(original_text.lstrip())
        self.chars = self.chars[num_blanks-1:]
        self.update_bbox(rect=self.cal_bbox())
        return True


    def rstrip(self):
        '''Remove blanks at the right side, but keep one blank.'''
        original_text = self.text
        if not original_text.endswith(' '*2): return False

        # keep one blank
        num_blanks = len(original_text) - len(original_text.rstrip())
        self.chars = self.chars[:1-num_blanks]
        self.update_bbox(rect=self.cal_bbox())
        return True


    def store(self):
        res = super().store()
        res.update({
            'color': self.color,
            'font': self.font,
            'size': self.size,
            'text_scale': self.text_scale,
            'line_height': self.line_height, 
            'flags': self.flags,
            'text': self.text,
            'style': self.style,
            'char_spacing': self.char_spacing
        }) # not storing chars for space saving
        if self.baseline_shift:
            res["baseline_shift"] = self.baseline_shift
        return res


    def plot(self, page, stroke: tuple = (0, 0, 0), width: float = 0,
             fill: tuple | None = None, dashes: str | None = None, *, color: tuple | None = None):
        """Shade the span without obscuring the text on the debug page."""
        if color is not None:
            stroke = color
        if fill is None and width == 0:
            fill = stroke
        super().plot(page, stroke, width, fill, dashes)


    def _fragment(self, chars, bbox):
        # The selected characters are already in the new list. Substituting
        # it during deepcopy avoids cloning and discarding every glyph, while
        # retaining independent styles and any other attached span metadata.
        return self._copy({id(self.chars): chars}).update_bbox(bbox)


    def split(self, rect:Shape, horizontal:bool=True):
        """Split span with the intersection: span-intersection-span.

        Args:
            rect (Shape): Target shape to split this text span.
            horizontal (bool, optional): Text direction. Defaults to True.

        Returns:
            list: Split text spans.
        """
        # any intersection in this span?
        # NOTE: didn't consider the case that an underline is out of a span
        intsec = rect.bbox & self.bbox

        # no, then add this span as it is
        # Note the case bool(intsec)=True but intsec.get_area()=0
        if intsec.is_empty: return [self]

        # yes, then split spans:
        # - add new style to the intersection part
        # - keep the original style for the rest
        split_spans = [] # type: list[TextSpan]

        # expand the intersection area, e.g. for strike through line,
        # the intersection is a `line`, i.e. a rectangle with very small height,
        # so expand the height direction to span height
        if horizontal:
            intsec.y0 = self.bbox.y0
            intsec.y1 = self.bbox.y1
        else:
            intsec.x0 = self.bbox.x0
            intsec.x1 = self.bbox.x1

        # calculate chars in the format rectangle
        # combine an index with enumerate(), so the second element is the char
        f = lambda items: items[1].contained_in_rect(rect, horizontal)
        index_chars = list(filter(f, enumerate(self.chars)))

        # then we get target chars in a sequence
        pos = index_chars[0][0] if index_chars else -1 # start index -1 if nothing found
        length = len(index_chars)
        pos_end = max(pos+length, 0) # max() is used in case: pos=-1, length=0

        # split span with the intersection: span-intersection-span
        # left part if exists
        if pos > 0:
            if horizontal:
                bbox = (self.bbox.x0, self.bbox.y0, intsec.x0, self.bbox.y1)
            else:
                bbox = (self.bbox.x0, intsec.y1, self.bbox.x1, self.bbox.y1)
            split_spans.append(self._fragment(self.chars[:pos], bbox))

        # middle intersection part if exists
        if length > 0:
            bbox = (intsec.x0, intsec.y0, intsec.x1, intsec.y1)
            split_span = self._fragment(self.chars[pos:pos_end], bbox)
            split_span._parse_text_format(rect, horizontal)  # update style
            split_spans.append(split_span)

        # right part if exists
        if pos_end < len(self.chars):
            if horizontal:
                bbox = (intsec.x1, self.bbox.y0, self.bbox.x1, self.bbox.y1)
            else:
                bbox = (self.bbox.x0, self.bbox.y0, self.bbox.x1, intsec.y0)
            split_spans.append(self._fragment(self.chars[pos_end:], bbox))

        return split_spans


    def _parse_text_format(self, rect:Shape, horizontal:bool=True):
        """Parse text style based on the position to a rect shape.

        Args:
            rect (Shape): Target rect shape representing potential text style.
            horizontal (bool, optional): Horizontal text direction. Defaults to True.

        Returns:
            bool: Parsed text style successfully or not.
        """

        # Skip table border/shading
        if rect.equal_to_type(RectType.BORDER) or rect.equal_to_type(RectType.SHADING):
            return False

        # set hyperlink
        if rect.equal_to_type(RectType.HYPERLINK):
            if not isinstance(rect, Hyperlink):
                return False
            if rect.target_page is None and not constants.valid_link_uri(rect.uri):
                return False
            self.style.append({
                'type': rect.type,
                'color': rect.color,
                **rect.destination
            })
            return True

        # considering text direction
        idx = 1 if horizontal else 0

        # recognize text format based on rect and the span it applying to
        # region height
        h_rect = rect.bbox[idx+2] - rect.bbox[idx]
        h_span = self.bbox[idx+2] - self.bbox[idx]

        # distance to span bottom border
        d = abs(self.bbox[idx+2] - rect.bbox[idx])

        # highlight: both the rect height and overlap must be large enough
        if h_rect >= 0.5*h_span:
            # In general, highlight color isn't white
            if rect.color != rgb_value((1,1,1)) and \
                self.get_main_bbox(rect, constants.FACTOR_MAJOR):
                rect.type = RectType.HIGHLIGHT

        # near to bottom of span? yes, underline
        elif d <= 0.25*h_span:
            rect.type = RectType.UNDERLINE

        # near to center of span? yes, strike-through-line
        elif 0.35*h_span < d < 0.75*h_span:
            rect.type = RectType.STRIKE

        # check rect type again
        if not rect.is_determined: return False

        style =  {
            'type': rect.type,
            'color': rect.color
        }
        self.style.append(style)

        return True


    def intersects(self, rect):
        '''Create new TextSpan object with chars contained in given bbox.

        Args:
            rect (fitz.Rect): Target bbox.
        '''
        # add span directly if fully contained in bbox
        if rect.contains(self.bbox):
            return self.copy()

        # no intersection
        if not rect.intersects(self.bbox):
            return TextSpan()

        # Measure the selected characters once. Rebuilding a rounded
        # rectangle on every append is expensive on long table rows.
        bbox = fitz.Rect()
        chars = []
        for char in self.chars:
            if char.get_main_bbox(rect, constants.FACTOR_A_HALF):
                chars.append(char)
                bbox |= char.bbox
        return self._fragment(chars, bbox)


    def make_docx(self, paragraph, *, rtl_paragraph=False):
        '''Add text span to a docx paragraph, and set text style, e.g.
        font, color, underline, hyperlink, etc.

        .. note::
            Hyperlink and its style is parsed separately from pdf. For instance, regarding a general
            hyperlink with an underline, the text and uri is parsed as hyperlink itself, while the
            underline is treated as a normal text style.
        '''
        # Create hyperlink in particular, otherwise add a run directly
        for style in self.style:
            if style['type']==RectType.HYPERLINK.value and self.text.strip():
                if 'target_page' in style:
                    docx_run = docx.add_page_link(paragraph, style['target_page'], self.text)
                elif constants.valid_link_uri(style.get("uri")):
                    docx_run = docx.add_hyperlink(paragraph, style['uri'], self.text)
                else:
                    # An incomplete destination in an older layout must not
                    # hide its visible text or create an invalid relationship.
                    continue
                break
        else:
            docx_run = paragraph.add_run(self.text)

        # set text style, e.g. font, underline and highlight
        self._set_text_format(docx_run, rtl_paragraph=rtl_paragraph)

        if self.char_spacing:
            docx.set_char_spacing(docx_run, self.char_spacing)
        if self.baseline_shift:
            docx.raise_text(docx_run, self.baseline_shift)


    def _set_text_format(self, docx_run, *, rtl_paragraph=False):
        '''Set text format for ``python-docx.run`` object.'''
        # set style
        # https://python-docx.readthedocs.io/en/latest/api/text.html#docx.text.run.Font

        # basic font style
        # line['flags'] is an integer, encoding bool of font properties:
        # bit 0: superscripted (2^0)
        # bit 1: italic (2^1)
        # bit 2: serifed (2^2)
        # bit 3: monospaced (2^3)
        # bit 4: bold (2^4)
        docx_run.font.superscript = bool(self.flags & 1)
        docx_run.italic = bool(self.flags & 2**1)
        docx_run.bold = bool(self.flags & 2**4)

        # font name
        font_name = self.font
        docx_run.font.name = font_name
        docx_run._element.rPr.rFonts.set(qn('w:eastAsia'), font_name) # for CJK characters
        color = self.color
        for style in self.style:
            if style['type'] == RectType.HYPERLINK.value:
                color = color or style.get('color', 0)
                # Internal references, such as a printed table of contents,
                # retain their original typography even in a partial export.
                if 'target_page' not in style and not any(
                        item['type'] == RectType.UNDERLINE.value for item in self.style):
                    docx_run.font.underline = True
                break
        docx_run.font.color.rgb = RGBColor(*rgb_component(color))

        # font size
        # NOTE: only x.0 and x.5 is accepted in docx, so set character scaling accordingly
        # if the font size doesn't meet this condition.
        font_size = round(self.size*2)/2.0
        docx_run.font.size = Pt(font_size)
        if rtl_paragraph or not self.text.isascii():
            # Digits may be separate spans. They also inherit the complex
            # script size in a bidi paragraph, even when written left to right.
            directions = {bidirectional(c) for c in self.text}
            has_rtl = bool(directions & {"R", "AL"})
            if rtl_paragraph or has_rtl:
                docx.set_complex_script(docx_run, rtl=has_rtl and "L" not in directions)

        # adjust by set scaling
        scale = self.size / (font_size or self.size or 1)
        if abs(scale - 1.0) < 0.01:
            scale = 1.0
        if self.text_scale != 1.0 or scale != 1.0:
            docx.set_char_scaling(docx_run, self.text_scale * scale)

        # font style parsed from PDF rectangles:
        # e.g. highlight, underline, strike-through-line
        for style in self.style:

            t = style['type']
            # Built-in method is provided to set highlight in python-docx,but supports only
            # limited colors; so, set character shading instead if out of highlight color scope.
            if t==RectType.HIGHLIGHT.value:
                docx.set_char_shading(docx_run, style['color'])

            # underline set with built-in method `font.underline` has a same color with text.
            # so, try to set a different color with xml if necessary
            elif t==RectType.UNDERLINE.value:
                if self.color==style['color']:
                    docx_run.font.underline = True
                else:
                    docx.set_char_underline(docx_run, style['color'])

            # same color with text for strike line
            elif t==RectType.STRIKE.value:
                docx_run.font.strike = True
