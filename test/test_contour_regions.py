"""Find inner graphics in page coordinates without rescanning an entire page."""

import cv2 as cv
import numpy as np
import pytest

from pdf2docx.common.algorithm import inner_contours, recursive_xy_cut, xy_project_profile


def draw_panel(image, x, y):
    image[y:y+23, x:x+27] = 255
    image[y+2:y+21, x+2:x+25] = 0
    image[y+6:y+13, x+7:x+17] = 255


def test_separate_regions_keep_absolute_coordinates(monkeypatch):
    page = np.zeros((83, 108), dtype=np.uint8)
    for x in (0, 81):
        for y in (0, 60):
            draw_panel(page, x, y)
    original = page.copy()
    page.flags.writeable = False
    sizes = []
    find = cv.findContours

    def observe(image, *args, **kwargs):
        sizes.append(image.shape)
        return find(image, *args, **kwargs)

    monkeypatch.setattr(cv, "findContours", observe)
    boxes = recursive_xy_cut(page)
    assert len(boxes) == 4
    for box in boxes:
        assert all(type(value) is int for value in box)
        x, y, _, _ = box
        assert inner_contours(page, box, 10, 7) == [(x+7, y+6, x+17, y+13)]
    assert sizes == [(23, 27)] * 4
    np.testing.assert_array_equal(page, original)


@pytest.mark.parametrize("width, height", [(11, 7), (10, 8), (20, 30)])
def test_size_thresholds_apply_inside_the_crop(width, height):
    page = np.zeros((71, 60), dtype=np.uint8)
    draw_panel(page, 13, 19)
    assert not inner_contours(page, (13, 19, 40, 42), width, height)


@pytest.mark.parametrize("box", [(2, 2, 18, 8), (0, 0, 1, 1), (0, 0, 0, 0),
                                 (0, 10, 20, 10), (2, 2, -2, 8), (-4, -5, -2, -1),
                                 (24, 10, 100, 40)])
def test_empty_or_outside_crop_has_no_contours(box):
    page = np.zeros((12, 20), dtype=np.uint8)
    page[-2:, -4:] = 255
    assert inner_contours(page, box, 0, 0) == []


@pytest.mark.parametrize("shape", [(0, 8), (8, 0), (0, 0)])
def test_empty_projection_is_blank(shape):
    binary = np.zeros(shape, dtype=np.uint8)
    source = np.zeros((*shape, 3), dtype=np.uint8)
    assert recursive_xy_cut(binary) == []
    with np.errstate(all="raise"):
        assert np.all(xy_project_profile(source, binary) == 255)


def test_region_clips_to_canvas_for_noncontiguous_input():
    page = np.zeros((23, 54), dtype=np.uint8)[:, ::2]
    draw_panel(page, 0, 0)
    assert inner_contours(page, (-8, -9, 50, 40), 0, 0) == [(7, 6, 17, 13)]
