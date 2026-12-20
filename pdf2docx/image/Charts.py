"""Recognize dense vector bar charts that would otherwise become tiny table cells."""

from collections import defaultdict

import pymupdf as fitz

from ..common.constants import xml_text
from .ImageSettings import ImageSettings
from .ImagesExtractor import ImagesExtractor


def _chart_panels(drawings):
    """Find many thin bars sharing an axis, with distinct lengths and positions."""
    groups = defaultdict(list)
    backgrounds = []
    for drawing in drawings:
        items = drawing["items"]
        if len(items) != 1 or items[0][0] != "re" or not drawing.get("fill"):
            continue
        rect = fitz.Rect(drawing["rect"])
        if rect.is_empty:
            continue
        if drawing["fill"] == (1.0, 1.0, 1.0):
            if drawing["type"] == "f" and drawing.get("fill_opacity", 1) == 1:
                backgrounds.append(rect)
            continue
        # Vertical and horizontal bars may start at either end of the axis.
        axis = 0 if rect.width >= rect.height else 1
        thickness = rect[3 - axis] - rect[1 - axis]
        if not 2 <= thickness <= 9 or max(rect.width, rect.height) < 2 * thickness:
            continue
        for edge in (axis, axis + 2):
            groups[edge, round(rect[edge], 1), round(thickness, 1)].append(rect)

    panels = []
    for (edge, _, _), bars in groups.items():
        if len(bars) < 12:
            continue
        start = 1 - edge % 2
        positions = {round(r[start], 1) for r in bars}
        ends = {round(r[(edge + 2) % 4], 1) for r in bars}
        if len(positions) < 12 or len(ends) < 8:
            continue
        bounds = fitz.Rect()
        for rect in bars:
            bounds |= rect
        if sum(r[start + 2] - r[start] for r in bars) >= 0.5 * (bounds[start + 2] - bounds[start]):
            panels.append(bounds)
    return panels, backgrounds


def _labels(blocks, bounds):
    """Avoid splitting or duplicating text that crosses a figure boundary."""
    labels = []
    for block in blocks:
        for line in block.get("lines", []):
            rect = fitz.Rect(line["bbox"])
            if not bounds.intersects(rect):
                continue
            if not bounds.contains(rect):
                return []
            if any(span["size"] > 10 for span in line["spans"]):
                return []
            text = "".join(c["c"] for span in line["spans"] for c in span["chars"]).strip()
            if text:
                labels.append(xml_text(text))
    return labels


def extract_charts(page, drawings, blocks, images, links, settings):
    """Keep a self-contained bar chart and its labels together as one picture."""
    if len(drawings) < 13 or page.rotation or settings["ocr"] == 2 or not settings["rasterize_bar_charts"]:
        return drawings, blocks, []
    panels, backgrounds = _chart_panels(drawings)
    if not panels:
        return drawings, blocks, []

    pictures: list[dict] = []
    for bounds in sorted(backgrounds, key=lambda r: -r.get_area()):
        if not any(bounds.contains(panel) for panel in panels):
            continue
        if not page.rect.contains(bounds) or bounds.get_area() > 0.8 * page.rect.get_area():
            continue
        if any(bounds.intersects(obj["bbox"]) for group in (pictures, images, links) for obj in group):
            continue
        # Skip full-page backgrounds, large text and ambiguous boundaries.
        labels = _labels(blocks, bounds)
        if len(labels) < 12:
            continue
        drawings = [d for d in drawings if not bounds.contains(fitz.Rect(d["rect"]))]
        if settings["ignore_images"]:
            # Remove the bars and background while keeping the original labels.
            continue
        extractor = ImagesExtractor(page, ImageSettings.from_settings(settings))
        chart = extractor.clip_page_to_dict(
            bounds, clip_image_res_ratio=settings["clip_image_res_ratio"], keep_text=True
        )
        chart["description"] = "Bar chart. " + " | ".join(labels)
        pictures.append(chart)
        remaining = []
        for block in blocks:
            lines = [line for line in block["lines"] if not bounds.contains(fitz.Rect(line["bbox"]))]
            if lines:
                remaining.append({**block, "lines": lines})
        blocks = remaining
    return drawings, blocks, pictures
