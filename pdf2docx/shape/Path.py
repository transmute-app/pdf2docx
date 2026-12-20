'''
Objects representing PDF path (stroke and filling) extracted from pdf drawings and annotations.

Data structure based on results of ``page.get_drawings()``::

    {
        'color': (x,x,x) or None,  # stroke color
        'fill' : (x,x,x) or None,  # fill color
        'width': float,            # line width
        'closePath': bool,         # whether to connect last and first point
        'rect' : rect,             # page area covered by this path
        'items': [                 # list of draw commands: lines, rectangle or curves.
            ("l", p1, p2),         # a line from p1 to p2
            ("c", p1, p2, p3, p4), # cubic Bézier curve from p1 to p4, p2 and p3
                                   # are the control points
            ("re", rect),          # a rect represented with two diagonal points
            ("qu", quad)           # a quad represented with four corner points
        ],
        ...
    }

References:
    - https://pymupdf.readthedocs.io/en/latest/page.html#Page.get_drawings
    - https://pymupdf.readthedocs.io/en/latest/faq.html#extracting-drawings

.. note::
    Paths are transformed to displayed coordinates before they reach this
    class. PyMuPDF returns original page coordinates for drawing commands.
'''

from functools import cached_property

import pymupdf as fitz
from ..common.share import rgb_value
from ..common import constants


def _point_bounds(points):
    """Bounds of the vertices and control points of one subpath."""
    vertices = iter(points)
    left, top = next(vertices)
    right, bottom = left, top
    for x, y in vertices:
        if x < left:
            left = x
        elif x > right:
            right = x
        if y < top:
            top = y
        elif y > bottom:
            bottom = y
    return round(left, 2), round(top, 2), round(right, 2), round(bottom, 2)


class Segment:
    '''A segment of path, e.g. a line or a rectangle or a curve.'''
    def __init__(self, item):
        self.points = item[1:]

    def to_strokes(self, width:float, color:list): return []


class L(Segment):
    '''Line path with source ``("l", p1, p2)``.'''

    @property
    def length(self):
        '''Length of line.'''
        x0, y0 = self.points[0]
        x1, y1 = self.points[1]
        return ((x1-x0)**2+(y1-y0)**2)**0.5


    def to_strokes(self, width:float, color:list):
        """Convert to stroke dict.

        Args:
            width (float): Specify width for the stroke.
            color (list): Specify color for the stroke.

        Returns:
            list: A list of ``Stroke`` dicts.

        .. note::
            A line corresponds to one stroke, but considering the consistence,
            the return stroke dict is append to a list. So, the length of list
            is always 1.
        """
        strokes = []
        strokes.append({
                'start': self.points[0],
                'end'  : self.points[1],
                'width': width,
                'color': rgb_value(color)
            })
        return strokes


class R(Segment):
    '''Rect path with source ``("re", rect)``.'''
    def __init__(self, item):
        # corner points
        # NOTE: center line of path without stroke width considered
        x0, y0, x1, y1 = item[1]
        self.points = [
            (x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0) # close path
            ]


    def to_strokes(self, width:float, color:list):
        """Convert each edge to stroke dict.

        Args:
            width (float): Specify width for the stroke.
            color (list): Specify color for the stroke.

        Returns:
            list: A list of ``Stroke`` dicts.

        .. note::
            One Rect path is converted to a list of 4 stroke dicts.
        """
        strokes = []
        for i in range(len(self.points)-1):
            strokes.append({
                    'start': self.points[i],
                    'end'  : self.points[i+1],
                    'width': width * 2.0, # seems need adjustment by * 2.0
                    'color': rgb_value(color)
                })
        return strokes


class Q(R):
    '''Quad path with source ``("qu", quad)``.'''
    def __init__(self, item):
        # four corner points
        # NOTE: center line of path without stroke width considered
        ul, ur, ll, lr = item[1]
        self.points = [ul, ur, lr, ll, ul] # close path


class C(Segment):
    '''Bezier curve path with source ``("c", p1, p2, p3, p4)``.'''


class Segments:
    '''A sub-path composed of one or more segments.'''
    def __init__(self, items:list, close_path=False):
        self._instances = [] # type: list[Segment]
        for item in items:
            if   item[0] == 'l' : self._instances.append(L(item))
            elif item[0] == 'c' : self._instances.append(C(item))
            elif item[0] == 're': self._instances.append(R(item))
            elif item[0] == 'qu': self._instances.append(Q(item))

        # close path
        if close_path:
            item = ('l', self._instances[-1].points[-1], self._instances[0].points[0])
            line = L(item)
            if line.length>1e-3: self._instances.append(line)


    def __iter__(self): return (instance for instance in self._instances)


    @property
    def points(self):
        '''Connected points of segments.'''
        points = []
        for segment in self._instances:
            points.extend(segment.points)
        return points


    @property
    def is_iso_oriented(self):
        '''ISO-oriented criterion: the ratio of real area to bbox exceeds 0.9.'''
        bbox_area = self.bbox.get_area()
        return bbox_area==0 or self.area/bbox_area>=constants.FACTOR_MOST


    @property
    def area(self):
        '''Calculate segments area with Green formulas. Note the boundary of Bezier curve
        is simplified with its control points.

        * https://en.wikipedia.org/wiki/Shoelace_formula
        '''
        points = self.points
        start, end = points[0], points[-1]
        if abs(start[0]-end[0])+abs(start[1]-end[1])>1e-3:
            return 0.0 # open curve

        # closed curve
        area = 0.0
        for i in range(len(points)-1):
            x0, y0 = points[i]
            x1, y1 = points[i+1]
            area += x0*y1 - x1*y0

        return abs(area/2.0)


    @property
    def bbox(self):
        '''Calculate segments bbox. '''
        return fitz.Rect(_point_bounds(self.points))


    def to_strokes(self, width:float, color:list):
        """Convert each segment to a ``Stroke`` dict.

        Args:
            width (float): Specify stroke width.
            color (list): Specify stroke color.

        Returns:
            list: A list of ``Stroke`` dicts.
        """
        strokes = []
        for segment in self._instances:
            strokes.extend(segment.to_strokes(width, color))
        return strokes


    def to_fill(self, color:list):
        """Convert segment closed area to a ``Fill`` dict.

        Args:
            color (list): Specify fill color.

        Returns:
            dict: ``Fill`` dict.
        """
        return {
            'bbox' : list(self.bbox),
            'color': rgb_value(color)
        }


class Path:
    '''Path extracted from PDF, consist of one or more ``Segments``.'''
    def __init__(self, raw:dict):
        '''Init path in real page CS.

        Args:
            raw (dict): Raw dict extracted with `PyMuPDF`, see link
            https://pymupdf.readthedocs.io/en/latest/page.html#Page.get_drawings
        '''
        # all path properties
        self.raw = raw
        self.path_type = raw['type'] # s, f, or fs

        self._commands = tuple(raw["items"])
        self._close_path = self.is_fill or raw.get("closePath", False)
        self.bbox = self._bounds(raw.get("width") or 0.0)


    @staticmethod
    def _group_segments(items):
        """Yield connected lines and curves, with each rectangle or quad on its own."""
        segments: list[tuple] = []
        cursor = None
        for item in items:
            if item[0] in ("l", "c"):
                if segments and item[1] != cursor:
                    yield segments
                    segments = []
                segments.append(item)
                cursor = item[-1]
            elif item[0] in ("re", "qu"):
                if segments:
                    yield segments
                    segments = []
                yield [item]
        if segments:
            yield segments


    def _segments(self):
        for group in self._group_segments(self._commands):
            yield Segments(group, self._close_path)


    @cached_property
    def items(self) -> list[Segments]:
        """Build the editable segments only when needed."""
        return list(self._segments())


    def _bounds(self, width):
        # Technical drawings can contain tens of thousands of disconnected
        # subpaths. Measure these directly, including the control points.
        # The implicit closing edge cannot change a subpath's bounds.
        bounds = fitz.Rect()
        count = 0
        for group in self._group_segments(self._commands):
            if group[0][0] in ("re", "qu"):
                points = Segments(group).points
            elif len(group) == 1:
                points = group[0][1:]
            else:
                points = (p for item in group for p in item[1:])
            x0, y0, x1, y1 = _point_bounds(points)
            if x0 == x1 or y0 == y1:
                x0, y0, x1, y1 = x0 - width, y0 - width, x1 + width, y1 + width
            if x0 >= x1 or y0 >= y1:
                continue
            # Use native unions when extending the bounds or establishing
            # MuPDF's coordinate precision on the second nonempty subpath.
            if (count < 2 or x0 < bounds.x0 or y0 < bounds.y0
                    or x1 > bounds.x1 or y1 > bounds.y1):
                bounds.include_rect((x0, y0, x1, y1))
            count += 1
        return bounds


    @property
    def is_stroke(self): return 's' in self.path_type

    @property
    def is_fill(self): return 'f' in self.path_type

    @cached_property
    def is_iso_oriented(self):
        """Stop at the first non-rectangular component of a vector drawing."""
        parts = self.items if len(self._commands) <= 1 else self._segments()
        return all(part.is_iso_oriented for part in parts)


    def to_shapes(self):
        """Convert path to ``Shape`` raw dicts.

        Returns:
            list: A list of ``Shape`` dict.
        """
        iso_shapes = []

        # convert to strokes
        white = (1,1,1)
        if self.is_stroke:
            stroke_color = self.raw.get('color', white) # white stroke by default
            width = self.raw.get('width', 0.0)
            iso_shapes.extend(self._to_strokes(width, stroke_color))

        # convert to rectangular fill
        if self.is_fill:
            fill_color = self.raw.get('fill', white) # white filling by default
            iso_shapes.extend(self._to_fills(fill_color))

        return iso_shapes


    def _to_strokes(self, width:float, color:list):
        '''Convert path to ``Stroke`` raw dicts.

        Returns:
            list: A list of ``Stroke`` dict.
        '''
        strokes = []
        for segments in self.items:
            strokes.extend(segments.to_strokes(width, color))
        return strokes


    def _to_fills(self, color:list):
        '''Convert path to ``Fill`` raw dicts.

        Returns:
            list: A list of ``Fill`` dict.

        .. note::
            The real filling area of this path may be not a rectangle.
        '''
        fills = []
        for segments in self.items:
            fills.append(segments.to_fill(color))
        return fills


    def plot(self, canvas):
        ''' Plot path for debug purpose.

        Args:
            canvas: ``PyMuPDF`` drawing canvas by ``page.new_shape()``.

        Reference:

            https://pymupdf.readthedocs.io/en/latest/faq.html#extracting-drawings
        '''
        # draw each entry of the 'items' list
        for item in self._commands:
            if item[0] == "l":  # line
                canvas.draw_line(item[1], item[2])
            elif item[0] == "re":  # rectangle
                canvas.draw_rect(item[1])
            elif item[0] == "qu":  # quad
                canvas.draw_quad(item[1])
            elif item[0] == "c":  # curve
                canvas.draw_bezier(item[1], item[2], item[3], item[4])
            else:
                raise ValueError("unhandled drawing", item)

        # now apply the common properties to finish the path
        canvas.finish(
            fill=self.raw.get("fill", None),  # fill color
            color=self.raw.get("color", None),  # line color
            dashes=self.raw.get("dashes", None),  # line dashing
            even_odd=self.raw.get("even_odd", False),  # control color of overlaps
            closePath=self.raw.get("closePath", False),  # whether to connect last and first point
            lineJoin=self.raw.get("lineJoin", 0),  # how line joins should look like
            lineCap=max(self.raw["lineCap"]) if "lineCap" in self.raw else 0,  # how line ends should look like
            width=self.raw.get("width", 1),  # line width
            stroke_opacity=self.raw.get("stroke_opacity", 1),  # same value for both
            fill_opacity=self.raw.get("fill_opacity", 1)  # opacity parameters
            )
