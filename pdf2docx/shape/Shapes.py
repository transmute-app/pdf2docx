'''A group of ``Shape`` instances.'''

from collections.abc import Iterable
from typing import TYPE_CHECKING

import pymupdf as fitz

from .Shape import Shape, Stroke, Fill, Hyperlink
from ..common.share import RectType
from ..common.Collection import Collection, ElementCollection
from ..common import share
from ..common import constants


if TYPE_CHECKING:
    from ..table.TableBlock import TableBlock


_BorderEnd = tuple[tuple[int, float, float], float]


class Shapes(ElementCollection[Shape]):
    ''' A collection of ``Shape`` instances: ``Stroke`` or ``Fill``.'''

    def restore(self, raws:list):
        '''Clean current instances and restore them from source dicts.'''
        self.reset()
        # Distinguish specified type by key like `start`, `end` and `uri`.
        shape: Shape
        for raw in raws:
            if 'start' in raw:
                shape = Stroke(raw)
            elif 'uri' in raw or 'target_page' in raw:
                shape = Hyperlink(raw)
            else:
                shape = Fill(raw)
            # add to list
            self.append(shape)
        return self


    def _update_bbox(self, e:Shape):
        ''' override. Do nothing.'''


    @property
    def strokes(self):
        ''' Stroke Shapes, including table border, text underline and strike-through.'''
        instances = list(filter(
            lambda shape: isinstance(shape, Stroke), self._instances))
        return Shapes(instances)


    @property
    def fillings(self):
        ''' Fill Shapes, including cell shading and highlight.'''
        # white bg-color is by default, so ignore those fillings
        instances = list(filter(
            lambda shape: isinstance(shape, Fill) and \
                shape.color != share.rgb_value((1,1,1)), self._instances))
        return Shapes(instances)


    @property
    def hyperlinks(self):
        ''' Hyperlink Shapes.'''
        instances = list(filter(
            lambda shape: isinstance(shape, Hyperlink), self._instances))
        return Shapes(instances)


    @property
    def table_strokes(self):
        '''Potential table borders.'''
        instances = list(filter(
            lambda shape: shape.has_potential_type(RectType.BORDER), self._instances))
        return ElementCollection(instances)


    @property
    def table_fillings(self):
        '''Potential table shadings.'''
        instances = list(filter(
            lambda shape: shape.has_potential_type(RectType.SHADING), self._instances))
        return ElementCollection(instances)


    @property
    def text_style_shapes(self):
        '''Potential text style based shapes,
        e.g. underline, strike-through, highlight and hyperlink.'''
        def f(shape):
            return shape.has_potential_type(RectType.HIGHLIGHT) or \
                    shape.has_potential_type(RectType.UNDERLINE) or \
                    shape.has_potential_type(RectType.STRIKE) or \
                    shape.has_potential_type(RectType.HYPERLINK)
        # A hyperlink can overlap another link or underline. Keep the first
        # occurrence of each shape so style precedence survives a round trip.
        instances = dict.fromkeys(filter(f, self._instances))
        return ElementCollection(instances)


    def clean_up(self, max_border_width:float, shape_min_dimension:float):
        """Clean rectangles.

        * Delete shapes out of page.
        * Delete small shapes (either width or height).
        * Merge shapes with same filling color.
        * Detect semantic type.

        Args:
            max_border_width (float): The max border width.
            shape_min_dimension (float): Ignore shape if both width and height
                is lower than this value.
        """
        if not self._instances: return

        # remove small shapes or shapes out of page; and
        # update bbox in case part of the shape is out of page
        page_bbox = fitz.Rect(self.parent.bbox)
        # Path coordinates are rounded to tenths of a point.
        paper = page_bbox + (0.1, 0.1, -0.1, -0.1)
        cleaned_shapes = []
        fragments = []
        for s in self:
            if max(s.bbox.width, s.bbox.height) < shape_min_dimension:
                if isinstance(s, Fill) and page_bbox.contains(s.bbox):
                    fragments.append(s)
                continue
            bbox_in_page = s.bbox.intersect(page_bbox)
            if bbox_in_page.is_empty: continue # shapes out of page
            # A full-page white fill is the paper. Including it in the
            # layout sets all margins to zero and hides column-wide rules.
            if isinstance(s, Fill) and s.color == 0xFFFFFF and bbox_in_page.contains(paper):
                continue
            cleaned_shapes.append(s.update_bbox(bbox_in_page)) # ignore out of page part

        if fragments:
            self._extend_borders(cleaned_shapes, fragments, max_border_width)

        # merge normal shapes if same filling color
        merged_shapes = self._merge_shapes(cleaned_shapes)

        # convert Fill instance to Stroke if looks like stroke
        shapes = []
        for shape in merged_shapes:
            if isinstance(shape, Fill):
                stroke = shape.to_stroke(max_border_width)
                shapes.append(stroke if stroke else shape)
            else:
                shapes.append(shape)
        self.reset(shapes)

        # detect semantic type
        self._parse_semantic_type()


    def assign_to_tables(self, tables: Iterable["TableBlock"] | None):
        """Add Shape to associated cells of given tables.

        Args:
            tables: Table blocks in assignment order.
        """
        if tables is None: return
        tables = list(tables)
        if not tables: return

        # assign shapes to table region
        shapes_in_tables = [[] for _ in tables] # type: list[list[Shape]]
        shapes = []   # type: list[Shape]
        for shape in self._instances:
            # exclude explicit table borders which belongs to current layout
            if shape.equal_to_type(RectType.BORDER) or shape.equal_to_type(RectType.SHADING):
                shapes.append(shape)
                continue

            for table, shapes_in_table in zip(tables, shapes_in_tables):
                # fully contained in one table
                if table.bbox.contains(shape.bbox):
                    shapes_in_table.append(shape)
                    break

                # not possible in current table, then check next table
                elif not table.bbox.intersects(shape.bbox):
                    continue

            # Now, this shape belongs to previous layout
            else:
                shapes.append(shape)

        # assign shapes to associated cells
        for table, shapes_in_table in zip(tables, shapes_in_tables):
            # no contents for this table
            if not shapes_in_table: continue
            table.assign_shapes(shapes_in_table)

        self.reset(shapes)


    def plot(self, page):
        '''Plot shapes for debug purpose.
        Different colors are used to display the shapes in detected semantic types, e.g.
        yellow for text based shape (stroke, underline and highlight). Due to overlaps
        between Stroke and Fill related groups, some shapes are plot twice.

        Args:
            page (fitz.Page): pdf page.
        '''
        # Table based shapes
        # - table shading
        color = (152/255, 251/255, 152/255)
        for shape in self.table_fillings: shape.plot(page, color)

        # - table borders
        color = (0, 0, 0)
        for shape in self.table_strokes: shape.plot(page, color)

        # Text based shapes
        # - underline
        # - strike-through
        # - highlight
        # - hyperlink
        color = (1, 1, 0)
        for shape in self.text_style_shapes: shape.plot(page, color)


    @staticmethod
    def _extend_borders(shapes, fragments, max_width):
        """Rejoin filled rules whose corners are painted as tiny rectangles.

        Producers can paint every intersection separately. Dropping those
        pieces leaves a gap larger than the table connection tolerance.
        Require exact edge contact, width and color in the rounded page
        coordinates. Isolated dots never become table borders.
        """
        for axis in (0, 1):
            other = 1 - axis

            def key(fill):
                return fill.color, fill.bbox[other], fill.bbox[other + 2]

            before: dict[_BorderEnd, float] = {}
            after: dict[_BorderEnd, float] = {}
            for piece in fragments:
                if piece.bbox.is_empty:
                    continue
                start, end = piece.bbox[axis], piece.bbox[axis + 2]
                line = key(piece)
                before[line, end] = min(start, before.get((line, end), start))
                after[line, start] = max(end, after.get((line, start), end))

            for shape in shapes:
                if not isinstance(shape, Fill):
                    continue
                box = list(share.rect_coords(shape.bbox))
                width = box[other + 2] - box[other]
                if width > max_width or width >= box[axis + 2] - box[axis]:
                    continue
                line = key(shape)
                start, end = box[axis], box[axis + 2]
                while (line, start) in before:
                    start = before[line, start]
                while (line, end) in after:
                    end = after[line, end]
                if (start, end) != (box[axis], box[axis + 2]):
                    box[axis], box[axis + 2] = start, end
                    shape.update_bbox(box)


    @staticmethod
    def _merge_axis(shapes, gap):
        """Sweep along the axis where shapes cover less of the overall extent."""
        if not shapes:
            return 1
        boxes = [shape.bbox for shape in shapes]
        width = max(b.x1 for b in boxes) - min(b.x0 for b in boxes)
        height = max(b.y1 for b in boxes) - min(b.y0 for b in boxes)
        # Compare total lengths relative to the spread along each axis
        # without dividing by zero on a column or row of collapsed boxes.
        across = sum(b.width + gap for b in boxes)
        down = sum(b.height + gap for b in boxes)
        return 0 if across * height < down * width else 1


    @staticmethod
    def _merge_shapes(shapes):
        '''Merge shapes if same filling color. Note the merged bbox must match source shapes
        as more as possible.'''
        # shapes excluding hyperlink first
        normal_shapes = list(filter(
            lambda shape: not shape.is_determined, shapes))

        gap = constants.TINY_DIST

        def connected(a, b):
            if a.color != b.color:
                return False
            # Avoid building temporary rectangles for distant shapes on
            # the other axis. Leave exact edge and empty-box tests to fitz.
            first, second = a.bbox, b.bbox
            if (first.x0 > second.x1 + gap or second.x0 > first.x1 + gap
                    or first.y0 > second.y1 + gap or second.y0 > first.y1 + gap):
                return False
            return a.bbox.intersects(b.get_expand_bbox(gap))

        axis = Shapes._merge_axis(normal_shapes, gap)
        groups = Collection(normal_shapes)._group_neighbors(connected, axis, max_gap=gap)

        merged_shapes = []
        for group in groups:
            bounds = group.bbox
            merged_area = bounds.get_area()
            sum_area = sum(shape.bbox.get_area() for shape in group)
            # Thin borders may collapse to a line after coordinate rounding.
            if merged_area > 0 and sum_area / merged_area >= constants.FACTOR_ALMOST:
                merged_shapes.append(group[0].update_bbox(bounds))
            else:
                merged_shapes.extend(group)

        # add hyperlinks back
        hyperlinks = filter(lambda shape: shape.equal_to_type(RectType.HYPERLINK), shapes)
        merged_shapes.extend(hyperlinks)
        return merged_shapes


    def _parse_semantic_type(self):
        ''' Detect shape type based on the position to text blocks.

        .. note::
            Stroke shapes are grouped on connectivity to each other, but in some cases,
            the gap between borders and underlines/strikes are very close, which leads
            to an incorrect table structure. So, it's required to distinguish them in
            advance, though we needn't to ensure 100% accuracy. They are finally determined
            when parsing table structure and text format.
        '''
        # blocks in page (the original blocks without any further processing)
        blocks = self._parent.blocks
        blocks.sort_in_reading_order()

        # check positions between shapes and text blocks
        for shape in self._instances:
            shape.parse_semantic_type(blocks)
