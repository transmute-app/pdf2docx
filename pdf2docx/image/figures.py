"""Check a proposed figure crop before removing any editable content."""

import pymupdf as fitz

from ..page.contents import bounds


def figure_paths(box, drawings, *obstacles):
    """Return enclosed paths, or None for a crossing path, picture or link."""
    if any(box.intersects(item["bbox"]) for group in obstacles for item in group):
        return None
    paths = []
    for drawing in drawings:
        rect = fitz.Rect(drawing["rect"])
        # A rule can have zero height before adding the pen width.
        if "s" in drawing["type"]:
            pad = max(0.05, (drawing.get("width") or 0) / 2)
            rect += (-pad, -pad, pad, pad)
        if not box.intersects(rect):
            continue
        if box.contains(rect):
            paths.append(drawing)
        elif not (rect.contains(box) and drawing["type"] == "f"
                  and drawing.get("fill") == (1.0, 1.0, 1.0)):
            return None
        # A larger white background can stay in place behind a smaller crop.
    return paths


def remaining_content(drawings, blocks, used_paths, used_lines):
    """Keep only the unclaimed paths and lines, with fresh block bounds."""
    if used_paths:
        drawings = [path for path in drawings if id(path) not in used_paths]
    if not used_lines:
        return drawings, blocks
    remaining = []
    for block in blocks:
        lines = [line for line in block["lines"] if id(line) not in used_lines]
        if lines:
            remaining.append({**block, "lines": lines, "bbox": bounds(lines)})
    return drawings, remaining
