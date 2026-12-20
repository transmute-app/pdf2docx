"""Keep the printer's crop marks, color bars and targets out of page flow."""

import pymupdf as fitz

from ..common.share import BlockType
from .ImageSettings import ImageSettings
from .ImagesExtractor import ImagesExtractor


def _trim_offsets(drawings, width, height):
    """Find symmetric pairs of short perpendicular marks in all four corners."""
    limit = min(72, width / 8, height / 8)
    corners: list[list[list[float]]] = [[[], []] for _ in range(4)]
    for drawing in drawings:
        x0, y0, x1, y1 = drawing["rect"]
        if min(x1, width - x0) > limit or min(y1, height - y0) > limit:
            continue
        dx, dy = x1 - x0, y1 - y0
        if min(dx, dy) > 2 or not 8 <= max(dx, dy) <= 36 or (drawing.get("width") or 0) > 2:
            continue
        corner = corners[(x0 > width / 2) + 2 * (y0 > height / 2)]
        if dx < dy:
            corner[0].append(min(x1, width - x0))
        else:
            corner[1].append(min(y1, height - y0))

    if not all(x and y for x, y in corners):
        return None
    # Dual trim marks are common. Use the innermost of each pair and
    # allow a point of registration error on either side.
    offsets = []
    for axis in (0, 1):
        values = [max(corner[axis]) for corner in corners]
        if max(values) - min(values) > 2 or min(values) < 8:
            return None
        offsets.append(max(values) + 2)
    return offsets


def extract_printer_marks(page, drawings, text, images, links, settings):
    """Anchor clear outer strips at their PDF coordinates before parsing tables."""
    if page.rotation or len(drawings) < 8:
        return drawings, []
    width, height = page.rect.width, page.rect.height
    offsets = _trim_offsets(drawings, width, height)
    if not offsets:
        return drawings, []

    x, y = offsets
    # Include the corners with the top and bottom strips only.
    strips = (fitz.Rect(0, 0, width, y), fitz.Rect(0, height - y, width, height),
              fitz.Rect(0, y, x, height - y), fitz.Rect(width - x, y, width, height - y))
    clips = []
    remaining = drawings
    for strip in strips:
        outside = []
        clip = fitz.Rect()
        for drawing in remaining:
            pad = max(0.5, (drawing.get("width") or 0) / 2)
            box = fitz.Rect(drawing["rect"]) + (-pad, -pad, pad, pad)
            visible = box & page.rect
            if not visible.is_empty and strip.contains(visible):
                clip |= visible
            else:
                outside.append(drawing)
        if clip.is_empty:
            continue
        if any(clip.intersects(obj["bbox"]) for group in (text, images, links) for obj in group):
            continue
        # A rule extending into the article can belong to a grid.
        if any(clip.intersects(d["rect"]) and not fitz.Rect(d["rect"]).contains(page.rect)
               for d in outside):
            continue
        clips.append(clip)
        remaining = outside

    if not clips or settings["ignore_images"] or settings["ocr"] == 2:
        return remaining, []

    extractor = ImagesExtractor(page, ImageSettings.from_settings(settings))
    pictures = []
    with extractor.reuse_clips():
        for clip in clips:
            picture = extractor.clip_page_to_dict(
                clip, rm_image=True, clip_image_res_ratio=settings["clip_image_res_ratio"]
            )
            picture["type"] = BlockType.FLOAT_IMAGE.value
            pictures.append(picture)
    return remaining, pictures
