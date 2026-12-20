"""A zero vector gap separates distinct drawings without losing their interiors."""

from io import BytesIO
from zipfile import ZipFile

import numpy as np
from PIL import Image
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.common.algorithm import recursive_xy_cut


@pytest.mark.parametrize("gap", [0, 0.5, 1, 2.0])
def test_contiguous_pixels_always_stay_together(gap):
    panel = np.full((20, 21), 255, dtype=np.uint8)
    assert recursive_xy_cut(panel, min_dx=gap, min_dy=gap) == [(0, 0, 21, 20)]


@pytest.mark.parametrize("threshold, groups", [(0, 3), (0.5, 3), (1, 3), (1.1, 2), (2, 2), (2.1, 1)])
@pytest.mark.parametrize("vertical", [True, False])
def test_measure_empty_space_between_groups(threshold, groups, vertical):
    image = np.full((5, 24), 255, dtype=np.uint8)
    image[:, 5] = 0
    image[:, 12:14] = 0
    if vertical:
        image = image.T
    result = recursive_xy_cut(image, min_dx=threshold, min_dy=threshold)
    assert len(result) == groups
    axis = int(vertical)
    assert result[0][axis] == 0 and result[-1][axis+2] == 24


@pytest.mark.parametrize("dx, dy", [(0, 0), (0, 2), (15, 0), (0.25, 0.5)])
@pytest.mark.parametrize("batch", [True, False])
def test_complete_circle_images_reach_word(dx, dy, batch):
    with fitz.open() as pdf:
        page = pdf.new_page(width=140, height=140)
        page.draw_circle((50, 70), 10, color=None, fill=(1, 0, 0))
        page.draw_circle((93, 70), 10, color=None, fill=(0, 0, 1))
        data = pdf.tobytes()
    output = BytesIO()
    with Converter(stream=data) as cv:
        convert = cv.convert_batched if batch else cv.convert
        with pytest.warns(DeprecationWarning, match="min_svg_gap"):
            convert(output, min_svg_gap_dx=dx, min_svg_gap_dy=dy)
    colors = []
    with ZipFile(output) as package:
        for member in package.namelist():
            if not member.startswith("word/media/"):
                continue
            with Image.open(BytesIO(package.read(member))) as image:
                assert 76 <= image.width <= 84 and 76 <= image.height <= 84
                colors.append(image.convert("RGB").getpixel((image.width // 2, image.height // 2)))
    assert sorted(colors) == [(0, 0, 255), (255, 0, 0)]
