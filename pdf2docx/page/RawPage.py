'''A wrapper of pdf page engine (e.g. PyMuPDF, pdfminer) to do the following work:

* extract source contents
* clean up blocks/shapes, e.g. elements out of page
* calculate page margin
* parse page structure roughly, i.e. section and column
'''

from abc import (ABC, abstractmethod)
from bisect import bisect_left
from itertools import chain
from .BasePage import BasePage
from ..layout.Section import Section
from ..layout.Column import Column
from ..shape.Shape import Hyperlink, Stroke
from ..text.Line import Line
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
                             or font_substitutions.get(Fonts._normalized_font_name(original).casefold())
                             or span.font)


    def take_margin_labels(self):
        """Separate isolated vertical identifiers from the article reading order."""
        labels = []
        for line in self.blocks:
            box = line.bbox
            if (not line.is_vertical_text or line.image_spans
                    or box.height < max(6 * box.width, self.height / 5)):
                continue
            # Require a clear strip all the way along the page. This rules
            # out vertical headings inside a ruled grid or a figure.
            others = (b.bbox for b in chain(self.blocks, self.shapes) if b is not line)
            if box.x1 < self.width / 8:
                isolated = all(other.x0 >= box.x1 + 5 for other in others)
            elif box.x0 > 7 * self.width / 8:
                isolated = all(other.x1 <= box.x0 - 5 for other in others)
            else:
                continue
            if not isolated:
                continue
            body = sum(b.is_horizontal_text and b.bbox.y0 < box.y1
                       and b.bbox.y1 > box.y0 and bool(b.raw_text.strip())
                       for b in self.blocks)
            if body >= 5:
                labels.append(line)

        if labels:
            self.blocks.reset([b for b in self.blocks if b not in labels])
        return labels


    def calculate_margin(self, **settings):
        """Calculate page margin.

        .. note::
            Ensure this method is run right after cleaning up the layout, so the page margin is
            calculated based on valid layout, and stay constant.
        """
        # Exclude hyperlink from shapes because hyperlink might exist out of page unreasonably,
        # while it should always within page since attached to text.
        shapes = Shapes([shape for shape in self.shapes if not isinstance(shape, Hyperlink)])

        # Picture-only pages still have content anchored to the page. Keep
        # their origin even after discarding the empty inline placeholders.
        if not self.blocks and not self.blocks.floating_image_blocks and not shapes:
            return self._blank_margin()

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
        """Find shared column gaps after measuring the page margins."""
        x0, y_ref, x1, _ = self.working_bbox
        elements = Collection([*self.blocks, *self.shapes])
        if not elements:
            return []

        sections: list[Section] = []
        lines = Collection()
        gutters = None
        rules: set[Stroke] = set()

        def close_section():
            nonlocal y_ref, lines, gutters, rules
            if not lines:
                return
            if gutters and (len(gutters) > 1 or rules):
                if not self._has_body_text(lines, gutters, x0, x1):
                    # Leave short labels and numeric grids to table detection.
                    gutters = None
            if not gutters and sections and sections[-1].num_cols == 1:
                column = sections[-1][0]
                column.union_bbox(lines)
                column.add_elements(lines)
            else:
                if gutters and rules:
                    lines = Collection(e for e in lines if e not in rules)
                section = self._create_section(gutters, lines, (x0, x1), y_ref)
                section.separator = bool(gutters and rules)
                sections.append(section)
            y_ref = sections[-1].bbox.y1
            lines = Collection()
            gutters = None
            rules = set()

        for row in elements.group_by_rows():
            cols, dividers = self._split_rules(row.group_by_columns())
            if gutters:
                # A short paragraph ending, an empty column or a group of
                # individual words can still fit between the same gaps.
                common = [self._extend_gutter(gap, cols) for gap in gutters]
                if all(common) and (not dividers or self._in_gaps(dividers, common)):
                    lines.extend(row)
                    rules.update(dividers)
                    gutters = common
                    continue
                if lines.bbox.height < settings["min_section_height"]:
                    gutters = None
                close_section()

            candidate = self._column_gutter(cols, x0, x1)
            if candidate is None and len(cols) >= 4:
                candidate = self._figure_gutter(cols, x0, x1)
            if candidate is not None:
                close_section()
                gutters = candidate
                rules.update(dividers)
            lines.extend(row)

        close_section()
        return sections

    @staticmethod
    def _in_gaps(rules, gaps):
        return len(gaps) == len(rules) and all(
            a < rule.x0 < b for (a, b), rule in zip(gaps, rules)
        )

    @staticmethod
    def _split_rules(cols):
        """A separate thin vertical rule between each pair is not a column."""
        if len(cols) in (3, 5):
            rules = cols[1::2]
            if all(len(c) == 1 and isinstance(c[0], Stroke) and c[0].vertical
                   and c[0].bbox.width <= 2 and c[0].bbox.height >= 48 for c in rules):
                return cols[::2], [c[0] for c in rules]
        return cols, []

    @staticmethod
    def _has_body_text(lines, gutters, left, right):
        """Require repeated long text lines in every proposed article column."""
        centers = [(a + b) / 2 for a, b in gutters]
        edges = [left, *centers, right]
        rows: list[set[int]] = [set() for _ in edges[1:]]
        for line in lines:
            if not isinstance(line, Line):
                continue
            i = bisect_left(centers, line.bbox.x1)
            if (line.bbox.width >= 0.5 * (edges[i + 1] - edges[i]) and
                    sum(c.isalpha() for c in line.raw_text) >= 10):
                rows[i].add(round(line.bbox.y0))
        return all(len(column) >= 3 for column in rows)

    @staticmethod
    def _column_gutter(cols, left, right):
        """Require two or three substantial groups of comparable available width."""
        if len(cols) not in (2, 3):
            return None
        boxes = [col.bbox for col in cols]
        gaps = [(a.x1, b.x0) for a, b in zip(boxes, boxes[1:])]
        edges = [left, *((a + b) / 2 for a, b in gaps), right]
        widths = [b - a for a, b in zip(edges, edges[1:])]
        if min(widths) <= 0 or max(widths) > 2 * min(widths):
            return None
        if any(box.width < width * 0.33 for box, width in zip(boxes, widths)):
            return None
        return gaps

    @staticmethod
    def _figure_gutter(cols, left, right):
        """Keep a multi-panel figure together beside a column of article text.

        A diagram often has several narrow image and label groups. Detect
        the prose column on the outside before treating these as a grid.
        """
        width = right - left
        for text, panels in ((cols[0], cols[1:]), (cols[-1], cols[:-1])):
            if not 0.36 * width <= text.bbox.width <= 0.54 * width:
                continue
            rows = {round(line.bbox.y0) for line in text
                    if isinstance(line, Line) and line.is_horizontal_text
                    and line.bbox.width >= 0.6 * text.bbox.width
                    and sum(c.isalpha() for c in line.raw_text) >= 10}
            if len(rows) < 3:
                continue
            # A single chart and its axis labels also produce narrow groups.
            # Keep those together in the existing chart layout.
            image_groups = sum(any(isinstance(line, Line) and line.image_spans
                                   for line in panel) for panel in panels)
            if image_groups < 2:
                continue
            if text is cols[0]:
                gap = text.bbox.x1, panels[0].bbox.x0
            else:
                gap = panels[-1].bbox.x1, text.bbox.x0
            if gap[1] - gap[0] >= 6:
                return [gap]
        return None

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
    def _create_section(gutters, elements:Collection, h_range:tuple, y_ref:float):
        """Place every element in its column in reading order."""
        centers = [(a + b) / 2 for a, b in gutters or ()]
        edges = [h_range[0], *centers, h_range[1]]
        groups = [Collection() for _ in edges[1:]]
        for element in elements:
            groups[bisect_left(centers, element.bbox.x1)].append(element)
        top = elements.bbox.y0
        columns = []
        for group, left, right in zip(groups, edges, edges[1:]):
            # Already in page coordinates, so do not rotate the bounds again.
            column = Column().update_bbox((left, top, right, group.bbox.y1))
            column.add_elements(group)
            columns.append(column)
        section = Section(space=0, columns=columns)
        section.before_space = round(max(top - y_ref, 0), 1)
        return section
