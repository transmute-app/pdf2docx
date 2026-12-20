"""Recognize dense vector bar charts that would otherwise become tiny table cells."""

from collections import defaultdict

import pymupdf as fitz

from ..common.constants import xml_text
from .figures import figure_paths, remaining_content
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


_LABEL_SIZE = 10


def _labels(blocks, bounds, plot):
    """Avoid splitting or duplicating text that crosses a figure boundary."""
    # Allow tick labels and an axis title outside the bars.
    gap = 2 * _LABEL_SIZE
    nearby = plot + (-gap, -gap, gap, gap)
    labels = []
    for block in blocks:
        for line in block.get("lines", []):
            rect = fitz.Rect(line["bbox"])
            if not bounds.intersects(rect):
                continue
            if not bounds.contains(rect) or not nearby.intersects(rect):
                return []
            if any(span["size"] > _LABEL_SIZE for span in line["spans"]):
                return []
            text = "".join(c["c"] for span in line["spans"] for c in span["chars"]).strip()
            if text:
                labels.append((line, xml_text(text)))
    return labels


def extract_charts(page, drawings, blocks, images, links, settings):
    """Keep a self-contained bar chart and its labels together as one picture."""
    if len(drawings) < 13 or page.rotation or settings["ocr"] == 2 or not settings["rasterize_bar_charts"]:
        return drawings, blocks, []
    panels, backgrounds = _chart_panels(drawings)
    if not panels:
        return drawings, blocks, []

    pictures: list[dict] = []
    used_paths: set[int] = set()
    used_lines: set[int] = set()
    for bounds in sorted(backgrounds, key=lambda r: r.get_area()):
        if not page.rect.contains(bounds) or bounds.get_area() > 0.8 * page.rect.get_area():
            continue
        plot = fitz.Rect()
        for panel in panels:
            if bounds.contains(panel):
                plot |= panel
        if plot.is_empty:
            continue
        labels = _labels(blocks, bounds, plot)
        if len(labels) < 12:
            continue
        paths = figure_paths(bounds, drawings, pictures, images, links)
        if paths is None:
            continue
        # Axis rules and tick marks stay close to the plotted bars. A grid
        # elsewhere on the same background must remain available as a table.
        pad = _LABEL_SIZE
        axes = plot + (-pad, -pad, pad, pad)
        if any(fitz.Rect(d["rect"]) != bounds and not axes.contains(d["rect"]) for d in paths):
            continue
        used_paths.update(id(path) for path in paths)
        panels = [panel for panel in panels if not bounds.contains(panel)]
        if settings["ignore_images"]:
            continue
        extractor = ImagesExtractor(page, ImageSettings.from_settings(settings))
        chart = extractor.clip_page_to_dict(
            bounds, clip_image_res_ratio=settings["clip_image_res_ratio"], keep_text=True
        )
        chart["description"] = "Bar chart. " + " | ".join(text for _, text in labels)
        pictures.append(chart)
        used_lines.update(id(line) for line, _ in labels)
    drawings, blocks = remaining_content(drawings, blocks, used_paths, used_lines)
    return drawings, blocks, pictures
