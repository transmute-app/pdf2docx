"""Check contour containment at shared edges and across overlapping frames."""

from random import Random

import cv2 as cv
import numpy as np
import pymupdf as fitz

from pdf2docx.common.algorithm import ContourIndex, inner_contours


def test_containers_agree_with_pdf_bounds_at_shared_edges():
    rng = Random(163)
    boxes = [(0, 0, 500, 500), (25, 25, 50, 50), (25, 25, 50, 50)]
    for _ in range(80):
        x, y = rng.randrange(-10, 90), rng.randrange(5, 130)
        boxes.append((x, y, x + rng.randrange(1, 80), y + rng.randrange(1, 80)))
    index = ContourIndex(boxes)
    queries = boxes + [
        (25, 25, 50, 50.01), (24.99, 25, 50, 50), (300, 405, 500, 500),
        (0.1, 0.1, 501, 502), (-5, -50, 500, 500),
    ]
    for target in queries:
        expected = [i for i, bounds in enumerate(boxes) if fitz.Rect(bounds).contains(target)]
        assert sorted(index.containers(target)) == expected
        assert index.contains(target) == bool(expected)
    assert not ContourIndex([]).contains(boxes[0])


def test_contour_order_is_independent_of_index_order(monkeypatch):
    # Two enclosing frames, two boxes inside both frames, one nested
    # drawing already covered by them and one independent drawing.
    boxes = [(0, 0, 90, 90), (2, 8, 60, 80), (5, 2, 80, 74),
             (30, 40, 55, 70), (10, 15, 29, 27), (32, 42, 45, 60), (62, 28, 70, 38)]
    parents = [-1, 0, 0, 0, 0, 3, 2]
    contours = [np.array([[[x0, y0]], [[x1 - 1, y1 - 1]]], dtype=np.int32)
                for x0, y0, x1, y1 in boxes]
    hierarchy = np.array([[[-1, -1, -1, parent] for parent in parents]])
    monkeypatch.setattr(cv, "findContours", lambda *args, **kwargs: (contours, hierarchy))
    page = np.zeros((90, 90), dtype=np.uint8)
    assert inner_contours(page, boxes[0], 1, 1) == [boxes[i] for i in (3, 4, 3, 4, 6)]


def test_sparse_rows_query_only_the_relevant_intervals():
    boxes = [(0, y, 10, y + 2) for y in range(0, 9000, 3)]
    index = ContourIndex(boxes)
    inspected = []

    class Entries(list):
        def __getitem__(self, position):
            inspected.append(position)
            return super().__getitem__(position)

    index.entries = Entries(index.entries)
    assert list(index.containers((1, 3001, 4, 3002))) == [1000]
    assert inspected == [1000]
