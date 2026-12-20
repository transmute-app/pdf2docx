"""The contour detector should consume live RGB samples without encoding a page."""

from types import SimpleNamespace

import cv2 as cv
import numpy as np
import pymupdf as fitz
import pytest

from pdf2docx.image.ImagesExtractor import ImagesExtractor


@pytest.mark.parametrize("grayscale", [True, False])
@pytest.mark.parametrize("mode", ["rgb", "rgba", "gray"])
def test_matches_the_decoded_png_and_owns_its_pixels(grayscale, mode, monkeypatch):
    channels = {"rgb": 3, "rgba": 4, "gray": 1}[mode]
    data = np.random.default_rng(54).integers(0, 256, (79, 111, channels), dtype=np.uint8)
    if mode == "rgba":
        data[:, :, :3] = np.minimum(data[:, :, :3], data[:, :, 3:])
    space = fitz.csGRAY if mode == "gray" else fitz.csRGB
    pixmap = fitz.Pixmap(space, 111, 79, data.tobytes(), mode == "rgba")
    expected = cv.imdecode(np.frombuffer(pixmap.tobytes(), np.uint8), cv.IMREAD_COLOR)
    if grayscale:
        expected = cv.cvtColor(expected, cv.COLOR_BGR2GRAY)

    if mode == "rgb":
        def forbidden(*args, **kwargs):
            pytest.fail("RGB page detection should only read a borrowed view")

        monkeypatch.setattr(fitz.Pixmap, "tobytes", forbidden)
        monkeypatch.setattr(fitz.Pixmap, "samples", property(forbidden))
        monkeypatch.setattr(cv, "imdecode", forbidden)

    actual = ImagesExtractor._pixmap_to_cv_image(pixmap, grayscale=grayscale)
    pixmap.clear_with(0)
    np.testing.assert_array_equal(actual, expected)


def test_row_padding_does_not_shift_pixels():
    data = bytes([255, 0, 0, 19, 30, 0, 0, 255, 42, 55])
    pixmap = SimpleNamespace(n=3, alpha=False, width=1, height=2,
                             stride=5, samples_mv=memoryview(data))
    actual = ImagesExtractor._pixmap_to_cv_image(pixmap)
    np.testing.assert_array_equal(actual, [[[0, 0, 255]], [[255, 0, 0]]])


def test_contour_detection_never_encodes_the_page(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected full-page PNG")

    with fitz.open() as pdf:
        page = pdf.new_page(width=170, height=170)
        page.draw_rect((20, 20, 100, 100), fill=(1, 0, 0), color=None)
        page.insert_text((110, 130), "Text")
        extractor = ImagesExtractor(page)
        monkeypatch.setattr(fitz.Pixmap, "tobytes", forbidden)
        with extractor.reuse_clips():
            assert extractor.detect_svg_contours(2, 2, 2, 2) == [((20, 20, 100, 100), [])]
        monkeypatch.setattr(extractor, "clip_page_to_pixmap", lambda **kw: SimpleNamespace(width=0, height=0))
        assert extractor.detect_svg_contours(2, 2, 2, 2) == []


def test_invalid_non_rgb_data_is_reported_before_color_conversion():
    pixmap = SimpleNamespace(n=1, tobytes=lambda: b"unreadable")
    with pytest.raises(ValueError, match="decode page image"):
        ImagesExtractor._pixmap_to_cv_image(pixmap, grayscale=True)
