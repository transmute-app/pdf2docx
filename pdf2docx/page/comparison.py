"""Local quality checks shared by the PDF comparison API and visual tests."""

from collections import Counter
import unicodedata

import cv2 as cv
import numpy as np
import pymupdf as fitz


def character_counts(text):
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return Counter(c for c in normalized if c.isalnum())


def _page_image(page, max_side):
    # Keep the pixel grid bounded even for posters. The regression suite
    # uses its original one-pixel-per-point grid to keep baselines stable.
    scale = 1.0
    if max_side:
        scale = min(1.0, max_side / max(1, page.rect.width, page.rect.height))
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB, alpha=False)
    image = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
    return cv.cvtColor(image, cv.COLOR_RGB2BGR)


def _channel_ssim(a, b):
    """Mean structural similarity for one 8-bit channel, using the suite's 15px window.

    https://docs.opencv.org/4.x/d5/dc4/tutorial_video_input_psnr_ssim.html
    """
    a, b = np.float32(a), np.float32(b)

    def blur(x):
        return cv.GaussianBlur(x, (15, 15), 1.5)

    mean_a, mean_b = blur(a), blur(b)
    a2, b2, ab = mean_a * mean_a, mean_b * mean_b, mean_a * mean_b
    var_a = blur(a * a) - a2
    var_b = blur(b * b) - b2
    covariance = blur(a * b) - ab
    # Stabilizing terms (0.01 * 255)^2 and (0.03 * 255)^2.
    numerator = (2 * ab + 6.5025) * (2 * covariance + 58.5225)
    denominator = (a2 + b2 + 6.5025) * (var_a + var_b + 58.5225)
    return cv.mean(cv.divide(numerator, denominator))[0]


def page_similarity(before, after, diff_path=None, *, max_side=1024):
    """Compare pages on the source grid, one channel at a time to bound memory."""
    reference = _page_image(before, max_side)
    result = _page_image(after, max_side)
    if reference.shape != result.shape:
        height, width = reference.shape[:2]
        result = cv.resize(result, (width, height))
    if diff_path:
        cv.imwrite(str(diff_path), cv.absdiff(reference, result))
    if np.array_equal(reference, result):
        return 1.0
    return sum(_channel_ssim(reference[:, :, i], result[:, :, i]) for i in range(3)) / 3


def _size(page):
    if page is None:
        return None
    rect = page.rect
    return [round(rect.width, 2), round(rect.height, 2)]


def compare_pages(before, after):
    """Keep missing pages explicit. Never count an empty denominator as a perfect score."""
    entry = {
        "page_index": before.number if before is not None else None,
        "rendered_page_index": after.number if after is not None else None,
        "source_size": _size(before),
        "rendered_size": _size(after),
        "ssim": None,
        "character_recall": None,
        "character_precision": None,
    }
    if before is None or after is None:
        return entry
    entry["ssim"] = page_similarity(before, after)
    expected = character_counts(before.get_text())
    actual = character_counts(after.get_text())
    matched = (expected & actual).total()
    if expected:
        entry["character_recall"] = matched / expected.total()
    if actual:
        entry["character_precision"] = matched / actual.total()
    return entry
