from bisect import bisect_left, bisect_right
from collections import deque
from collections.abc import Iterable, Iterator, Sequence
from itertools import accumulate

import numpy as np
import cv2 as cv


# -------------------------------------------------------------------------------------------
# Intersection area of two iso-oriented rectangles
# -------------------------------------------------------------------------------------------
def get_area(bbox_1:tuple, bbox_2:tuple):
    x0, y0, x1, y1 = bbox_1
    u0, v0, u1, v1 = bbox_2

    # width of intersected area
    w = (x1-x0) + (u1-u0) - (max(x1, u1)-min(x0, u0))
    if w<=0: return 0

    # height of intersected area
    h = (y1-y0) + (v1-v0) - (max(y1, v1)-min(y0, v0))
    if h<=0: return 0

    return w*h


# -------------------------------------------------------------------------------------------
# Breadth First Search method for graph
# -------------------------------------------------------------------------------------------
def graph_bfs(graph: Sequence[Iterable[int]]) -> list[set[int]]:
    '''Breadth First Search graph (may be disconnected graph).
    
    Args:
        graph (list): GRAPH represented by adjacent list, [set(1,2,3), set(...), ...]
    
    Returns:
        list: A list of connected components
    '''
    # search graph
    # NOTE: generally a disconnected graph
    counted_indexes = set() # type: set[int]
    groups = []
    for i in range(len(graph)):
        if i in counted_indexes: continue
        # connected component starts...
        indexes = set(_graph_bfs_from_node(graph, i))
        groups.append(indexes)
        counted_indexes.update(indexes)

    return groups


def _graph_bfs_from_node(graph: Sequence[Iterable[int]], start: int) -> Iterator[int]:
    """Visit vertices in breadth-first order, queuing each vertex once."""
    # Many shapes can overlap the same region. Mark vertices on discovery
    # so space in the queue scales with the vertices instead of the edges.
    search_queue = deque([start])
    discovered = {start}
    while search_queue:
        current = search_queue.popleft()
        yield current
        for node in graph[current]:
            if node not in discovered:
                discovered.add(node)
                search_queue.append(node)


# -------------------------------------------------------------------------------------------
# Implementation of solving Rectangle-Intersection Problem according to algorithm proposed in
# paper titled "A Rectangle-Intersection Algorithm with Limited Resource Requirements".
# https://ieeexplore.ieee.org/document/5578313
# 
# - Input
# The rectangle is represented by its corner points, (x0, y0, x1, y1)
# 
# - Output
# The output is an Adjacent List of each rect, which could be used to initialize a GRAPH.
# -------------------------------------------------------------------------------------------
def rectangle_connections(boxes, dx, dy) -> list[set[int]]:
    """Return the adjacency sets of padded rectangles sharing positive area."""
    index_groups: list[set[int]] = []
    edges = []
    padding = (-dx, -dy, dx, dy)
    for i, rect in enumerate(boxes):
        index_groups.append(set())
        points = [a + b for a, b in zip(rect, padding)]
        # Negative tolerances can shrink a tiny picture past its center.
        # An empty rectangle never connects two unrelated elements.
        if points[0] >= points[2] or points[1] >= points[3]:
            continue
        edges.append((2 * i, points, points[0]))
        edges.append((2 * i + 1, points, points[2]))

    # A split through tied x coordinates can lose real intersections.
    # Give each edge a distinct rank. At a tie, close before opening
    # so mere contact has zero area, just as for y intervals.
    edges.sort(key=lambda edge: (edge[2], -(edge[0] % 2)))
    for rank, (index, rect, _) in enumerate(edges):
        rect[2 * (index % 2)] = rank
        edges[rank] = (index, rect, rank)
    solve_rects_intersection(edges, len(edges), index_groups)
    return index_groups


# procedure report(S, n)
# 1 Let V be the list of x-coordinates of the 2n vertical edges in S sorted in non-decreasing order.
# 2 Let H be the list of n y-intervals corresponding to the bottom and top y-coordinates of each rectangle.
# 3 Sort the elements of H in non-decreasing order by their bottom y-coordinates.
# 4 Call procedure detect(V, H, 2n).

def solve_rects_intersection(V:list, num:int, index_groups:list):
    '''Implementation of solving Rectangle-Intersection Problem.

    Performance::

        O(nlog n + k) time and O(n) space, where k is the count of intersection pairs.

    Args:
        V (list): Sorted x-edge ranks, [(index, ranked_rect, rank), ...].
        num (int): Count of V instances, equal to len(V).
        index_groups (list): Target adjacent list for connectivity between rects.
    
    Procedure ``detect(V, H, m)``::
    
        if m < 2 then return else
        - let V1 be the first ⌊m/2⌋ and let V2 be the rest of the vertical edges in V in the sorted order;
        - let S11 and S22 be the set of rectangles represented only in V1 and V2 but not spanning V2 and V1, respectively;
        - let S12 be the set of rectangles represented only in V1 and spanning V2; 
        - let S21 be the set of rectangles represented only in V2 and spanning V1
        - let H1 and H2 be the list of y-intervals corresponding to the elements of V1 and V2 respectively
        - stab(S12, S22); stab(S21, S11); stab(S12, S21)
        - detect(V1, H1, ⌊m/2⌋); detect(V2, H2, m − ⌊m/2⌋)
    '''
    if num < 2: return
    
    # start/end points of left/right intervals
    center_pos = int(num/2.0)
    X0, X, X1 = V[0][-1], V[center_pos-1][-1], V[-1][-1] 

    # split into two groups
    left = V[0:center_pos]
    right = V[center_pos:]

    # filter rects according to their position to each intervals
    S11 = list(filter( lambda item: item[1][2]<=X, left ))
    S12 = list(filter( lambda item: item[1][2]>=X1, left ))
    S22 = list(filter( lambda item: item[1][0]>X, right ))
    S21 = list(filter( lambda item: item[1][0]<=X0, right ))
    
    # intersection in x-direction is fulfilled, so check y-direction further
    _stab(S12, S22, index_groups)
    _stab(S21, S11, index_groups)
    _stab(S12, S21, index_groups)

    # recursive process
    solve_rects_intersection(left,  center_pos,     index_groups)
    solve_rects_intersection(right, num-center_pos, index_groups)


def _stab(S1:list, S2:list, index_groups:list):
    '''Check interval intersection in y-direction.
    
    Procedure ``stab(A, B)``::
        i := 1; j := 1
        while i ≤ |A| and j ≤ |B|
            if ai.y0 < bj.y0 then
            k := j
            while k ≤ |B| and bk.y0 < ai.y1
                reportPair(air, bks)
                k := k + 1
            i := i + 1
            else
            k := i
            while k ≤ |A| and ak.y0 < bj.y1
                reportPair(bjs, akr)
                k := k + 1
            j := j + 1
    '''
    if not S1 or not S2: return

    # sort
    S1.sort(key=lambda item: item[1][1])
    S2.sort(key=lambda item: item[1][1])

    i, j = 0, 0
    while i<len(S1) and j<len(S2):
        m, a, _ = S1[i]
        n, b, _ = S2[j]
        if a[1] < b[1]:
            k = j
            while k<len(S2) and S2[k][1][1] < a[3]:
                _report_pair(int(m/2), int(S2[k][0]/2), index_groups)
                k += 1
            i += 1
        else:
            k = i
            while k<len(S1) and S1[k][1][1] < b[3]:
                _report_pair(int(S1[k][0]/2), int(n/2), index_groups)
                k += 1
            j += 1


def _report_pair(i:int, j:int, index_groups:list):
    '''add pair (i,j) to adjacent list.'''
    if i == j:
        return
    index_groups[i].add(j)
    index_groups[j].add(i)



# -------------------------------------------------------------------------------------------
# Implementation of recursive X-Y cut algorithm, which is:
# a top-down page segmentation technique that decomposes a document image recursively into a 
# set of rectangular blocks.
# 
# - https://en.wikipedia.org/wiki/Recursive_X-Y_cut
# - Recursive X-Y Cut using Bounding Boxes of Connected Components by Jaekyu Ha, 
#   Robert M.Haralick and Ihsin T. Phillips
# -------------------------------------------------------------------------------------------
_Box = tuple[int, int, int, int]


def recursive_xy_cut(img_binary: np.ndarray, min_w: float = 0.0, min_h: float = 0.0,
                     min_dx: float = 15.0, min_dy: float = 15.0) -> list[_Box]:
    '''Split image with recursive xy-cut algorithm.
    
    Args:
        img_binary (np.ndarray): Binarized image with interesting region (255) and empty region (0).
        min_w (float): Ignore bbox if the width is less than this value.
        min_h (float): Ignore bbox if the height is less than this value.
        min_dx (float): Merge two bbox-es if the x-gap is less than this value.
        min_dy (float): Merge two bbox-es if the y-gap is less than this value.
    
    Returns:
        list: bbox (x0, y0, x1, y1) of split blocks.
    '''
    def xy_cut(arr: np.ndarray, top_left: tuple[int, int], res: list[_Box],
               min_w: float, min_h: float, min_dx: float, min_dy: float) -> None:
        x0, y0 = top_left
        h, w = arr.shape
        # cut along x-direction
        projection = np.count_nonzero(arr==255, axis=1)
        pos_y = _split_projection_profile(projection, min_w, min_dy)
        if not pos_y: return        

        # cut along y-direction for each part
        arr_y0, arr_y1 = pos_y
        for r0, r1 in zip(arr_y0, arr_y1):
            x_arr = arr[r0:r1, 0:w]
            projection = np.count_nonzero(x_arr==255, axis=0)
            pos_x = _split_projection_profile(projection, min_h, min_dx)
            if not pos_x: continue
            
            # determined the block bbox
            arr_x0, arr_x1 = pos_x
            if len(arr_x0)==1:
                res.append((int(x0 + arr_x0[0]), int(y0 + r0),
                            int(x0 + arr_x1[0]), int(y0 + r1)))
                continue
            
            # xy-cut recursively if the count of blocks > 1
            for c0, c1 in zip(arr_x0, arr_x1):
                y_arr = arr[r0:r1, c0:c1]
                top_left = (x0+c0, y0+r0)
                xy_cut(y_arr, top_left, res, min_w, min_h, min_dx, min_dy)

    # do xy-cut recursively
    res: list[_Box] = []
    xy_cut(arr=img_binary, top_left=(0, 0), res=res, 
            min_w=min_w, min_h=min_h, min_dx=min_dx, min_dy=min_dy)
    return res


def _split_projection_profile(arr_values: np.ndarray, min_value: float,
                              min_gap: float) -> tuple[np.ndarray, np.ndarray] | None:
    '''Split projection profile:

    ```
                              ┌──┐
         arr_values           │  │       ┌─┐───
             ┌──┐             │  │       │ │ |
             │  │             │  │ ┌───┐ │ │min_value
             │  │<- min_gap ->│  │ │   │ │ │ |
         ────┴──┴─────────────┴──┴─┴───┴─┴─┴─┴───
         0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16
    ```

    Args:
        arr_values (np.ndarray): 1-d array representing the projection profile.
        min_value (float): Ignore the profile if `arr_value` is less than `min_value`.
        min_gap (float): Ignore the gap if less than this value.

    Returns:
        tuple: Start indexes and end indexes of split groups.
    '''
    # all indexes with projection height exceeding the threshold
    arr_index = np.where(arr_values>min_value)[0]
    if not len(arr_index): return None

    # find zero intervals between adjacent projections
    # |  |                    ||
    # ||||<- zero-interval -> |||||
    # A cut requires at least one blank row or column. The distance
    # between adjacent occupied pixels is one, but the gap is zero.
    empty_pixels = np.diff(arr_index) - 1
    arr_diff_index = np.where(empty_pixels >= max(1, min_gap))[0]
    arr_zero_intvl_start = arr_index[arr_diff_index]
    arr_zero_intvl_end = arr_index[arr_diff_index+1]

    # convert to index of projection range:
    # the start index of zero interval is the end index of projection
    arr_start = np.insert(arr_zero_intvl_end, 0, arr_index[0])
    arr_end = np.append(arr_zero_intvl_start, arr_index[-1])
    arr_end += 1 # end index will be excluded as index slice

    return arr_start, arr_end


class ContourIndex:
    """Locate enclosing contour boxes without rebuilding a Rect for every pair."""

    def __init__(self, boxes: Sequence[_Box]):
        self.entries = sorted(enumerate(boxes), key=lambda item: item[1][1])
        self.tops = [box[1] for _, box in self.entries]
        # Prefix maxima retain tall contours that start far above a query.
        self.bottoms = list(accumulate((box[3] for _, box in self.entries), max))

    def containers(self, target: Sequence[float]) -> Iterator[int]:
        """Yield original indexes of boxes containing the target, including its edges."""
        x0, y0, x1, y1 = target
        start = bisect_left(self.bottoms, y1)
        stop = bisect_right(self.tops, y0)
        for i in range(start, stop):
            index, (left, top, right, bottom) = self.entries[i]
            if left <= x0 <= x1 <= right and top <= y0 <= y1 <= bottom:
                yield index

    def contains(self, target: Sequence[float]) -> bool:
        return next(self.containers(target), None) is not None


def inner_contours(img_binary: np.ndarray, bbox: _Box, min_w: float, min_h: float) -> list[_Box]:
    '''Find inner contours at the third level of the OpenCV contour tree.

    Args:
        img_binary (np.ndarray): Binarized image with interesting region (255) and empty region (0).
        bbox (tuple): The external bbox.
        min_w (float): Ignore contours if the bbox width is less than this value.
        min_h (float): Ignore contours if the bbox height is less than this value.

    Returns:
        list: A list of bbox-es of inner contours.
    '''
    
    # A page may contain hundreds of small regions. Give OpenCV just
    # the selected pixels and return contours in page coordinates.
    height, width = img_binary.shape
    x0, y0, x1, y1 = bbox
    x0, y0 = max(x0, 0), max(y0, 0)
    x1, y1 = min(x1, width), min(y1, height)
    if x1 <= x0 or y1 <= y0:
        return []
    region = np.ascontiguousarray(img_binary[y0:y1, x0:x1], dtype=np.uint8)
    contours, hierarchy = cv.findContours(
        region, cv.RETR_TREE, cv.CHAIN_APPROX_SIMPLE, offset=(x0, y0)
    )
    if hierarchy is None or not contours:
        return []

    # check first three level contours:    
    # * level-0, i.e. table bbox
    # * level-1, i.e. cell bbox
    # * level-2, i.e. region within cell
    # NOTE: only one dimension, i.e. the second, to be decided, so the
    # return value of np.where is a len==1 tuple
    level_0 = np.where(hierarchy[0,:,3]==-1)[0]    
    level_1 = np.where(np.isin(hierarchy[0,:,3], level_0))[0]    
    level_2 = np.where(np.isin(hierarchy[0,:,3], level_1))[0]

    # In general, we focus on only level 2, but considering edge case: level 2 contours 
    # might be counted as level 1 incorrectly, e.g. test/samples/demo-table-close-underline.pdf. 
    # So, get first the concerned level 1 contours, i.e. those contained by other level 1 contour.
    level_1_bbox_list: list[_Box] = []
    for i in level_1:
        x, y, w, h = cv.boundingRect(contours[int(i)])
        if w<min_w or h<min_h: continue
        level_1_bbox_list.append((x, y, x+w, y+h))

    index = ContourIndex(level_1_bbox_list)
    # Preserve the original outer-then-inner order, including repeated
    # containment in overlapping frames. Image paint order depends on it.
    inside: list[list[_Box]] = [[] for _ in level_1_bbox_list]
    for box in level_1_bbox_list:
        for outer in index.containers(box):
            if box != level_1_bbox_list[outer]:
                inside[outer].append(box)
    res = [box for group in inside for box in group]
    nested = ContourIndex(res)

    for i in level_2:
        x, y, w, h = cv.boundingRect(contours[int(i)])
        level_2_bbox = (x, y, x+w, y+h)
        if w<min_w or h<min_h: continue
        if nested.contains(level_2_bbox): continue
        res.append(level_2_bbox)
    
    return res


def xy_project_profile(img_source: np.ndarray, img_binary: np.ndarray,
                       gap: int = 5, dw: int | None = None, dh: int | None = None) -> np.ndarray:
    '''Projection profile along x and y direction.

    ```
           ┌────────────────┐
        dh │                │
           └────────────────┘
                 gap
           ┌────────────────┐ ┌───┐
           │                │ │   │
         h │     image      │ │   │
           │                │ │   │
           └────────────────┘ └───┘
                    w           dw
    ```

    Args:
        img_source (np.ndarray): Source image, e.g. RGB mode.
        img_binary (np.ndarray): Binarized image.
        gap (int, optional): Gap between sub-graph. Defaults to 5.
        dw (int, optional): Graph height of x projection profile. Defaults to None.
        dh (int, optional): Graph height of y projection profile. Defaults to None.

    Returns:
        np.ndarray: The combined graph data.
    '''
    # combined image
    h, w = img_binary.shape
    dh = dh or max(int(h/3), 15)
    dw = dw or max(int(w/3), 15)
    arr = 255*np.ones((h+dh+gap, w+dw+gap, 3), dtype=np.uint8)

    # source image
    arr[dh+gap:dh+gap+h, 0:w, :] = img_source

    if not h or not w:
        return arr

    # x projection
    vals = np.count_nonzero(img_binary==255, axis=1)
    for i, val in enumerate(vals):
        c = int(val/w*dw)
        arr[i+dh+gap, w+gap:w+gap+int(c), :] = 0
    
    # y projection
    vals = np.count_nonzero(img_binary==255, axis=0)
    for i, val in enumerate(vals):
        r = int(val/h*dh)
        arr[dh-r:dh, i, :] = 0

    return arr

