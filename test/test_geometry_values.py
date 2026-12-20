"""Coordinate handling across PyMuPDF versions and stored layout data."""

import pymupdf as fitz
import pytest

from pdf2docx.common.Element import Element
from pdf2docx.common.share import rect_coords
from pdf2docx.shape.Shape import Stroke


@pytest.mark.parametrize("factory", [fitz.Rect, fitz.IRect, tuple, list])
@pytest.mark.parametrize("coords", [(9, 5, -3, 5), (7, -3, 7, -3), (-1, 2, 90, 64)])
def test_coordinates_keep_empty_and_inverted_rectangles(factory, coords):
    rect = factory(coords)
    assert rect_coords(rect) == coords
    assert Element().update_bbox(rect).store() == {"bbox": coords}


@pytest.mark.parametrize("factory", [fitz.Rect, tuple, list])
def test_only_layout_storage_rounds_native_coordinates(factory):
    coords = (0.0625, -1.375, 2.8125, 3.625)
    rect = factory(coords)
    assert rect_coords(rect) == coords
    assert Element().update_bbox(rect).store()["bbox"] == (0.1, -1.4, 2.8, 3.6)


def test_get_main_bbox_keeps_input_geometry_unchanged():
    element = Element({"bbox": (1, 2, 20, 30)})
    rect = fitz.Rect(0, 3, 19, 31)
    for other in (rect, rect_coords(rect), Element({"bbox": rect})):
        assert element.get_main_bbox(other, 0.8) == fitz.Rect(0, 2, 20, 31)
    assert element.bbox == fitz.Rect(1, 2, 20, 30)
    assert rect == fitz.Rect(0, 3, 19, 31)


def test_rotation_retains_translation_only_for_positions():
    matrix = fitz.Matrix(0, 1, -1, 0, 90, 10)
    with Element.page_rotation(matrix):
        assert Element.pure_rotation_matrix() == fitz.Matrix(0, 1, -1, 0, 0, 0)
        assert Element({"bbox": (0, 1, 20, 30)}).store()["bbox"] == (60, 10, 89, 30)
    assert Element.pure_rotation_matrix() == fitz.Matrix(0)


def test_stroke_saves_precise_endpoints_separately_from_bounds():
    stroke = Stroke({"start": (8.875, 4.125), "end": (2.125, 4.125), "width": 0.5})
    stored = stroke.store()
    assert stored["start"] == (2.125, 4.125)
    assert stored["end"] == (8.875, 4.125)
    assert stored["bbox"] == (1.9, 3.9, 9.1, 4.4)
