"""Keep smoothly shaded backgrounds out of grid and paragraph detection."""

import pymupdf as fitz

from ..common.share import BlockType
from .ImageSettings import ImageSettings
from .ImagesExtractor import ImagesExtractor


def _strip(drawing):
    """Return the short axis of a thin rectangular fill, or None."""
    if drawing["type"] != "f" or not drawing.get("fill"):
        return None
    items = drawing["items"]
    if not ((len(items) == 1 and items[0][0] == "re") or
            (len(items) in (3, 4) and all(item[0] == "l" for item in items))):
        return None
    rect = fitz.Rect(drawing["rect"])
    if not (0 < min(rect.width, rect.height) <= 4 and max(rect.width, rect.height) >= 18):
        return None
    return 0 if rect.width < rect.height else 1


def _continues(first, previous, drawing, axis):
    """Consecutive bands share their ends and meet along a long edge."""
    a, b, c = first["rect"], previous["rect"], drawing["rect"]
    return (abs(a[1 - axis] - c[1 - axis]) < 0.3 and
            abs(a[3 - axis] - c[3 - axis]) < 0.3 and
            min(abs(b[axis] - c[axis + 2]), abs(b[axis + 2] - c[axis])) < 0.2 and
            all(abs(x - y) < 0.12 for x, y in zip(previous["fill"], drawing["fill"])))


def _bands(drawings):
    """Find runs of adjacent bands of gradually changing colors."""
    start = 0
    while start < len(drawings):
        axis = _strip(drawings[start])
        end = start + 1
        if axis is not None:
            while (end < len(drawings) and _strip(drawings[end]) == axis and
                   _continues(drawings[start], drawings[end - 1], drawings[end], axis)):
                end += 1
            if end - start >= 10:
                group = drawings[start:end]
                if len({d["fill"] for d in group}) >= 8:
                    yield group
        start = end


def _visible_bounds(page, seqnos):
    """Read clip levels only on pages that actually have a gradient.

    The ordinary drawing rectangle can extend far beyond the visible PDF
    column. MuPDF's scissor includes the intersection of enclosing clips.
    """
    clips: list[tuple[int, fitz.Rect]] = []
    for drawing in page.get_cdrawings(extended=True):
        level = drawing["level"]
        while clips and clips[-1][0] >= level:
            clips.pop()
        if drawing["type"] == "clip":
            clips.append((level, fitz.Rect(drawing["scissor"])))
        elif drawing.get("seqno") in seqnos:
            rect = fitz.Rect(drawing["rect"]) & page.rect
            if clips:
                rect &= clips[-1][1]
            yield drawing["seqno"], rect


def extract_gradients(page, drawings, settings):
    """Replace each gradient with one background, leaving its text editable."""
    if len(drawings) < 10 or page.rotation:
        return drawings, []
    bands = list(_bands(drawings))
    if not bands:
        return drawings, []

    seqnos = {d["seqno"] for group in bands for d in group}
    remaining = [d for d in drawings if d["seqno"] not in seqnos]
    if settings["ignore_images"] or settings["ocr"] == 2:
        return remaining, []

    visible = dict(_visible_bounds(page, seqnos))
    extractor = ImagesExtractor(page, ImageSettings.from_settings(settings))
    pictures: list[dict] = []
    with extractor.reuse_clips():
        for group in bands:
            bounds = fitz.Rect()
            for drawing in group:
                bounds |= visible[drawing["seqno"]]
            if bounds.is_empty:
                continue
            picture = extractor.clip_page_to_dict(
                bounds, rm_image=True, clip_image_res_ratio=settings["clip_image_res_ratio"]
            )
            picture["type"] = BlockType.FLOAT_IMAGE.value
            pictures.append(picture)
    return remaining, pictures
