'''A wrapper of pdf page engine (e.g. PyMuPDF, pdfminer) to do the following work:

* extract source contents
* clean up blocks/shapes, e.g. elements out of page
* calculate page margin
* parse page structure roughly, i.e. section and column
'''

from abc import (ABC, abstractmethod)
from .BasePage import BasePage
from ..layout.Section import Section
from ..layout.Column import Column
from ..shape.Shape import Hyperlink
from ..shape.Shapes import Shapes
from ..layout.Blocks import Blocks
from ..font.Fonts import Fonts
from ..text.TextSpan import TextSpan
from ..common.share import debug_plot
from ..common import constants
from ..common.Collection import Collection
from ..common.Element import Element


class RawPage(BasePage, ABC):
    '''A wrapper of page engine.'''

    def __init__(self, page_engine=None):
        ''' Initialize page layout.

        Args:
            page_engine (Object): Source pdf page.
        '''
        BasePage.__init__(self)
        self.page_engine = page_engine
        self.blocks = Blocks(parent=self)
        self.shapes = Shapes(parent=self)


    @abstractmethod
    def extract_raw_dict(self, **settings):
        '''Extract source data with page engine. Return a dict with the following structure:
        ```
            {
                "width" : w,
                "height": h,
                "blocks": [{...}, {...}, ...],
                "shapes" : [{...}, {...}, ...]
            }
        ```
        '''


    @property
    def text(self):
        '''All extracted text in this page, with images considered as ``<image>``.
        Should be run after ``restore()`` data.'''
        return '\n'.join([block.text for block in self.blocks])

    @property
    def raw_text(self):
        '''Extracted raw text in current page. Should be run after ``restore()`` data.'''
        return '\n'.join([block.raw_text for block in self.blocks])


    @debug_plot('Source Text Blocks')
    def restore(self, **settings):
        '''Initialize layout extracted with ``PyMuPDF``.'''
        raw_dict = self.extract_raw_dict(**settings)
        with Element.page_rotation(self.page_engine.rotation_matrix):
            self.blocks.restore(raw_dict.get('blocks', []))
        self.shapes.restore(raw_dict.get('shapes', []))
        return self.blocks


    @debug_plot('Cleaned Shapes')
    def clean_up(self, **settings):
        '''Clean up raw blocks and shapes, e.g.

        * remove negative or duplicated instances,
        * detect semantic type of shapes
        '''
        # clean up blocks first
        self.blocks.clean_up(
            settings['float_image_ignorable_gap'],
            settings['line_overlap_threshold'])
        # clean up shapes
        self.shapes.clean_up(
            settings['max_border_width'],
            settings['shape_min_dimension'])
        return self.shapes


    def process_font(self, fonts: Fonts, *, text_scale: float = 1.0, font_substitutions=None):
        '''Update font properties, e.g. font name, font line height ratio, of ``TextSpan``.

        Args:
            fonts (Fonts): Fonts parsed by ``fonttools``.
            text_scale (float): Horizontal scale for Word. Retain original PDF geometry.
            font_substitutions (dict): Optional case-folded face and family names.
        '''
        # get all text span
        spans = []
        for line in self.blocks:
            spans.extend([span for span in line.spans if isinstance(span, TextSpan)])

        # check and update font name, line height
        for span in spans:
            span.text_scale = text_scale
            original = span.font
            font = fonts.get(original)
            if font:
                span.font = font.name
                if font.line_height:
                    span.line_height = font.line_height * span.size
            if font_substitutions:
                # A face override is more specific than a family override.
                # Keep PDF metrics, size and emphasis for layout analysis.
                span.font = (font_substitutions.get(original.casefold())
                             or font_substitutions.get(span.font.casefold())
                             or span.font)


    def calculate_margin(self, **settings):
        """Calculate page margin.

        .. note::
            Ensure this method is run right after cleaning up the layout, so the page margin is
            calculated based on valid layout, and stay constant.
        """
        # Exclude hyperlink from shapes because hyperlink might exist out of page unreasonably,
        # while it should always within page since attached to text.
        shapes = Shapes([shape for shape in self.shapes if not isinstance(shape, Hyperlink)])

        # return default margin if no blocks exist
        if not self.blocks and not shapes: return (constants.ITP, ) * 4

        x0, y0, x1, y1 = self.bbox
        u0, v0, u1, v1 = self.blocks.bbox | shapes.bbox

        # margin
        left = max(u0-x0, 0.0)
        right = max(x1-u1-constants.MINOR_DIST, 0.0)
        top = max(v0-y0, 0.0)
        bottom = max(y1-v1, 0.0)

        # reduce calculated top/bottom margin to leave some free space
        top *= settings['page_margin_factor_top']
        bottom *= settings['page_margin_factor_bottom']

        # use normal margin if calculated margin is large enough
        return (
            min(constants.ITP, round(left, 1)),
            min(constants.ITP, round(right, 1)),
            min(constants.ITP, round(top, 1)),
            min(constants.ITP, round(bottom, 1)))


    def parse_section(self, **settings):
        '''Detect and create page sections.

        .. note::
            - Only two-columns Sections are considered for now.
            - Page margin must be parsed before this step.
        '''
        # bbox
        X0, Y0, X1, _ = self.working_bbox

        # collect all blocks (line level) and shapes
        elements = Collection()
        elements.extend(self.blocks)
        elements.extend(self.shapes)
        if not elements: return

        sections = []
        lines = Collection()
        gutter = None
        y_ref = Y0

        def close_section(lines, gutter, y_ref):
            if not lines:
                return y_ref
            if gutter is None and sections and sections[-1].num_cols == 1:
                column = sections[-1][0]
                column.union_bbox(lines)
                column.add_elements(lines)
            else:
                sections.append(self._create_section(gutter, lines, (X0, X1), y_ref))
            return sections[-1].bbox.y1

        for row in elements.group_by_rows():
            cols = row.group_by_columns()
            if gutter is not None:
                # A short paragraph ending, an empty column or a group of
                # individual words can still fit either side of the gap.
                continuation = self._extend_gutter(gutter, cols)
                if continuation is not None:
                    lines.extend(row)
                    gutter = continuation
                    continue
                if lines.bbox.height < settings["min_section_height"]:
                    gutter = None
                else:
                    y_ref = close_section(lines, gutter, y_ref)
                    lines = Collection()
                    gutter = None

            candidate = self._column_gutter(cols, X0, X1)
            if candidate is not None:
                y_ref = close_section(lines, None, y_ref)
                lines = Collection()
                gutter = candidate
            lines.extend(row)

        close_section(lines, gutter, y_ref)
        return sections

    @staticmethod
    def _column_gutter(cols, left, right):
        """Require two substantial groups of comparable available width."""
        if len(cols) != 2:
            return None
        first, second = cols[0].bbox, cols[1].bbox
        center = (first.x1 + second.x0) / 2
        widths = center - left, right - center
        if min(widths) <= 0 or max(widths) > 2 * min(widths):
            return None
        if first.width < widths[0] * 0.33 or second.width < widths[1] * 0.33:
            return None
        return first.x1, second.x0

    @staticmethod
    def _extend_gutter(gutter, cols):
        """Keep the widest common gap for this row and the rows above it."""
        left, right = gutter
        candidates = []
        for col in cols:
            box = col.bbox
            if box.x0 > left:
                candidates.append((left, min(right, box.x0)))
            left = max(left, box.x1)
            if left >= right:
                break
        if left < right:
            candidates.append((left, right))
        return max(candidates, key=lambda pair: pair[1] - pair[0], default=None)

    @staticmethod
    def _create_section(gutter, elements:Collection, h_range:tuple, y_ref:float):
        """Place every element in the column on its side of the shared gap."""
        X0, X1 = h_range
        if gutter is None:
            _, y0, _, y1 = elements.bbox
            # Note: do not use Column((X0, y0, X1, y1)) directly here. We have to set final bbox
            # per update_bbox to avoid double rotation in case page rotation exists.
            column = Column().update_bbox((X0, y0, X1, y1)) # this is final bbox, must use update_bbox
            column.add_elements(elements)
            section = Section(space=0, columns=[column])
            before_space = y0 - y_ref
        else:
            u = sum(gutter) / 2
            left = Collection(e for e in elements if e.bbox.x1 <= u)
            right = Collection(e for e in elements if e.bbox.x1 > u)
            box1, box2 = left.bbox, right.bbox
            top = min(box1.y0, box2.y0)
            column_1 = Column().update_bbox((X0, top, u, box1.y1))
            column_1.add_elements(left)
            column_2 = Column().update_bbox((u, top, X1, box2.y1))
            column_2.add_elements(right)
            section = Section(space=0, columns=[column_1, column_2])
            before_space = top - y_ref

        section.before_space = round(max(before_space, 0), 1)
        return section
