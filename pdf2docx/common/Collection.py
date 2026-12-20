# -*- coding: utf-8 -*-

'''A group of instances, e.g. Blocks, Lines, Spans, Shapes.
'''

from bisect import bisect_right
from collections.abc import Iterable, Iterator
from math import isfinite
from typing import Any, Generic, TypeVar

import pymupdf as fitz
from .constants import ALIGNMENT_EPSILON
from .Element import Element
from .share import IText, TextDirection, rect_coords
from .algorithm import (rectangle_connections, graph_bfs)


class BaseCollection:
    '''Base collection representing a list of instances.'''
    def __init__(self, instances: Iterable | None = None, parent=None):
        '''Initialize from an iterable of instances.'''
        self._parent = parent
        self._instances: list[Any] = []
        if instances is not None:
            self.extend(instances)

    def __getitem__(self, idx):
        try:
            instances = self._instances[idx]
        except IndexError:
            msg = f'Collection index {idx} out of range.'
            raise IndexError(msg)
        else:
            return instances

    def __iter__(self) -> Iterator[Any]: return iter(self._instances)

    def __len__(self): return len(self._instances)

    @property
    def parent(self): return self._parent


    @property
    def bbox(self):
        '''bbox of combined collection.'''
        rect = fitz.Rect()
        for instance in self._instances:
            rect |= instance.bbox
        return fitz.Rect([round(x, 1) for x in rect_coords(rect)]) # NOTE: round to avoid digital error


    def append(self, instance): 
        if not instance: return
        self._instances.append(instance)


    def _snapshot(self, instances: Iterable | None):
        """Read iterators before mutation, including iterators over this collection."""
        if instances is None:
            return ()
        if instances is self._instances or not isinstance(instances, (list, tuple)):
            return list(instances)
        return instances


    def extend(self, instances: Iterable | None):
        """Append the original items once, applying the usual parent and bounds updates."""
        for instance in self._snapshot(instances):
            self.append(instance)


    def reset(self, instances: Iterable | None = None):
        """Replace the contents with an iterable, or clear them when omitted."""
        items = self._snapshot(instances)
        self._instances = []
        self.extend(items)
        return self


    def store(self):
        '''Store attributes in json format.'''
        return [ instance.store() for instance in self._instances ]


    def restore(self, *args, **kwargs):
        '''Construct Collection from a list of dict.'''
        raise NotImplementedError


class Collection(BaseCollection, IText):
    '''Collection of instance focusing on grouping and sorting elements.'''
    
    @property
    def text_direction(self):
        '''Get text direction. All instances must have same text direction.''' 
        res = set(instance.text_direction for instance in self._instances)
        return list(res)[0] if len(res)==1 else TextDirection.MIX 


    def group(self, fun):
        """Group instances according to user defined criterion.

        Args:
            fun (function): with 2 arguments representing 2 instances (Element) and return bool.

        Returns:
            list: a list of grouped ``Collection`` instances.
        
        Examples 1::

            # group instances intersected with each other
            fun = lambda a,b: a.bbox & b.bbox
        
        Examples 2::

            # group instances aligned horizontally
            fun = lambda a,b: a.horizontally_aligned_with(b)
        
        .. note::
            It's equal to a GRAPH searching problem, build adjacent list, and then search graph
            to find all connected components.
        """
        # build adjacent list:
        # the i-th item is a set of indexes, which connected to the i-th instance.
        # A general predicate may connect disjoint elements.
        num = len(self._instances)
        index_groups: list[set[int]] = [set() for _ in range(num)]
        for i, instance in enumerate(self._instances):
            # connections of current instance to all instances after it
            for j in range(i+1, num):
                if fun(instance, self._instances[j]):
                    index_groups[i].add(j)
                    index_groups[j].add(i)

        # search graph -> grouped index of instance
        groups = graph_bfs(index_groups)
        return [self.__class__([self._instances[i] for i in group]) for group in groups]

    
    def _group_neighbors(self, fun, axis, *, text_direction=False, factor=0.0, max_gap=0.0):
        """Test pairs within max_gap on the chosen axis, in the original argument order."""
        items = self._instances
        if len(items) < 16 or factor < 0:
            return self.group(fun)
        if text_direction:
            # The predicate can choose an axis based on the first member.
            # No single coordinate can safely filter a mixed-direction group.
            direction = self.text_direction
            if direction in (TextDirection.MIX, TextDirection.IGNORE):
                return self.group(fun)
            if direction in (TextDirection.BOTTOM_TOP, TextDirection.TOP_BOTTOM):
                axis = 1 - axis
        intervals = [(item.bbox[axis], item.bbox[axis + 2], i) for i, item in enumerate(items)]
        if any(lo > hi or not isfinite(lo) or not isfinite(hi) for lo, hi, _ in intervals):
            return self.group(fun)
        intervals.sort()
        starts = [lo for lo, _, _ in intervals]
        neighbors: list[list[int]] = [[] for _ in items]
        for position, (_, end, i) in enumerate(intervals):
            stop = bisect_right(starts, end + max_gap + 2 * ALIGNMENT_EPSILON, lo=position + 1)
            for k in range(position + 1, stop):
                j = intervals[k][2]
                # Preserve the argument order of group(), including ties.
                first, second = (i, j) if i < j else (j, i)
                if fun(items[first], items[second]):
                    neighbors[i].append(j)
                    neighbors[j].append(i)
        # Match the insertion order of the exhaustive graph so equal-area
        # duplicates and rows with tied coordinates resolve the same way.
        adjacent = []
        for row in neighbors:
            row.sort()
            adjacent.append(set(row))
            row.clear()  # release each list as its adjacency set takes over
        groups = graph_bfs(adjacent)
        return [self.__class__([items[i] for i in group]) for group in groups]


    def group_by_connectivity(self, dx:float, dy:float):
        """Collect connected instances into same group.

        Args:
            dx (float): x-tolerances to define connectivity
            dy (float): y-tolerances to define connectivity

        Returns:
            list: a list of grouped ``Collection`` instances.
        
        .. note::
            * It's equal to a GRAPH traversing problem, which the critical point in 
              building the adjacent list, especially a large number of vertex (paths).

            * Checking intersections between paths is actually a Rectangle-Intersection 
              problem, studied already in many literatures.
        """
        index_groups = rectangle_connections((item.bbox for item in self), dx, dy)
        # search graph -> grouped index of instance
        groups = graph_bfs(index_groups)
        return [self.__class__([self._instances[i] for i in group]) for group in groups]
    
    
    def group_by_columns(self, factor:float=0.0, sorted:bool=True, text_direction:bool=False):
        '''Group elements into columns based on the bbox.'''
        # split in columns
        fun = lambda a,b: a.vertically_align_with(b, factor=factor, text_direction=text_direction)
        groups = self._group_neighbors(fun, 0, text_direction=text_direction, factor=factor)
        
        # increase in x-direction if sort
        if sorted: 
            idx = 3 if text_direction and self.is_vertical_text else 0
            groups.sort(key=lambda group: group.bbox[idx])

        return groups


    def group_by_rows(self, factor:float=0.0, sorted:bool=True, text_direction:bool=False):
        '''Group elements into rows based on the bbox.'''
        # split in rows
        fun = lambda a,b: a.horizontally_align_with(b, factor=factor, text_direction=text_direction)
        groups = self._group_neighbors(fun, 1, text_direction=text_direction, factor=factor)

        # increase in y-direction if sort
        if sorted: 
            idx = 0 if text_direction and self.is_vertical_text else 1
            groups.sort(key=lambda group: group.bbox[idx])

        return groups


    def group_by_physical_rows(self, sorted:bool=False, text_direction:bool=False):
        '''Group lines into physical rows.'''
        fun = lambda a,b: a.in_same_row(b)
        groups = self._group_neighbors(fun, 1, text_direction=True)

        # increase in y-direction if sort
        if sorted: 
            idx = 0 if text_direction and self.is_vertical_text else 1
            groups.sort(key=lambda group: group.bbox[idx])

        return groups


    def sort_in_reading_order(self):
        '''Sort collection instances in reading order (considering text direction), e.g.
            for normal reading direction: from top to bottom, from left to right.
        '''
        if self.is_horizontal_text:
            self._instances.sort(key=lambda e: (e.bbox.y0, e.bbox.x0, e.bbox.x1))
        else:
            start, end, sign = self.inline_axis
            self._instances.sort(key=lambda e: (-sign * e.bbox.x0, sign * e.bbox[start], sign * e.bbox[end]))
        return self


    def sort_in_line_order(self):
        '''Sort collection instances in a physical with text direction considered, e.g.
            for normal reading direction: from left to right.
        '''
        if not self.is_vertical_text:
            self._instances.sort(key=lambda e: (e.bbox.x0, e.bbox.y0, e.bbox.x1))
        else:
            start, end, sign = self.inline_axis
            self._instances.sort(key=lambda e: (sign * e.bbox[start], -sign * e.bbox.x0, sign * e.bbox[end]))
        return self


    def sort_in_reading_order_plus(self):
        '''Sort instances in reading order, especially for instances in same row. Taking 
        natural reading direction for example: reading order for rows, from left to right 
        for instances in row. In the following example, A comes before B::

                         +-----------+
            +---------+  |           |
            |   A     |  |     B     |
            +---------+  +-----------+
        
        Steps:

            * Sort elements in reading order, i.e. from top to bottom, from left to right.
            * Group elements in row.
            * Sort elements in row: from left to right.
        '''
        instances = []
        for row in self.group_by_physical_rows(sorted=True, text_direction=True):
            row.sort_in_line_order()
            instances.extend(row)        
        self.reset(instances)



_ElementT = TypeVar("_ElementT", bound=Element)


class ElementCollection(Collection, Generic[_ElementT]):
    '''Collection of ``Element`` instances.'''

    def __iter__(self) -> Iterator[_ElementT]:
        return iter(self._instances)


    def _update_bbox(self, e: _ElementT):
        '''Update parent bbox.'''
        if not self._parent is None: # Note: `if self._parent` does not work here
            self._parent.union_bbox(e)


    def append(self, e: _ElementT):
        """Append an instance, update parent's bbox accordingly and set the parent of the added instance.

        Args:
            e (Element): instance to append.
        """
        if not e: return
        self._instances.append(e)
        self._update_bbox(e)

        # set parent
        if not self._parent is None: e.parent = self._parent 


    def insert(self, nth: int, e: _ElementT):
        """Insert a Element and update parent's bbox accordingly.

        Args:
            nth (int): the position to insert.
            e (Element): the instance to insert.
        """        
        if not e: return
        self._instances.insert(nth, e)
        self._update_bbox(e)
        e.parent = self._parent # set parent

    
    def pop(self, nth:int):
        """Delete the ``nth`` instance.

        Args:
            nth (int): the position to remove.

        Returns:
            Collection: the removed instance.
        """        
        return self._instances.pop(nth)


    def is_flow_layout(self, line_separate_threshold:float, cell_layout=False):
        '''Whether contained elements are in flow layout or not.'''
        # float layout if vertical text but not cell layout, since vertical text 
        # will be simulated with stream table
        if not cell_layout and self.is_vertical_text:
            return False

        # flow layout if single column only
        if len(self)<=1: return True
        if len(self.group_by_columns())>1: return False

        # group in physical row and check distance between lines
        idx0, idx1, _ = self.inline_axis
        for row in self.group_by_physical_rows(text_direction=True):
            for i in range(1, len(row)):
                dis = abs(row[i].bbox[idx0]-row[i-1].bbox[idx1])
                if dis >= line_separate_threshold: return False

        return True


    def contained_in_bbox(self, bbox):
        '''Filter instances contained in target bbox.

        Args:
            bbox  (fitz.Rect): target boundary box.
        '''
        instances = list(filter(
            lambda e: bbox.contains(e.bbox), self._instances))
        return self.__class__(instances)


    def split_with_intersection(self, bbox:fitz.Rect, threshold:float=1e-3):
        """Split instances into two groups: one intersects with ``bbox``, the other not.

        Args:
            bbox (fitz.Rect): target rect box.
            threshold (float): It's intersected when the overlap rate exceeds this threshold. Defaults to 0.

        Returns:
            tuple: two group in original class type.
        """
        intersections, no_intersections = [], []
        for instance in self._instances:
            # A contains B => A & B = B
            intersection = instance.bbox & bbox
            if intersection.is_empty:
                no_intersections.append(instance)
            else:
                factor = round(intersection.get_area()/instance.bbox.get_area(), 2)
                if factor >= threshold:
                    intersections.append(instance)
                else:
                    no_intersections.append(instance)
        return self.__class__(intersections), self.__class__(no_intersections)
