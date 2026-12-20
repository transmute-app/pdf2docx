"""Preserve isolated display equations as pictures when requested."""

import re
from statistics import median

import pymupdf as fitz

from ..common.algorithm import graph_bfs, rectangle_connections
from ..page.contents import bounds
from .ImagesExtractor import ImagesExtractor
from .ImageSettings import ImageSettings


_MATH_FONT = re.compile(
    r"^(?:CM(?:MI|EX|SY)\d|MS[AB]M\d|LMMath|LatinModernMath|"
    r"CambriaMath|MathJax|AsanaMath|STIX.*Math|XITSMath|TeXGyre.*Math)", re.I
)
_SYMBOLS = re.compile(r"[∑∏∫∬∭√∞∂∇∈∉∪∩≈≠≤≥±∓\U0001d400-\U0001d7ff]")
_FUNCTIONS = {"sin", "cos", "tan", "log", "lim", "exp", "min", "max", "det", "sup", "inf"}
_NUMBER = re.compile(r"[(\[]\d+(?:\.\d+)*[a-z]?[)\]]")


def _text(line):
    return "".join(c["c"] for span in line["spans"] for c in span["chars"]).strip()


def _candidate(line, text):
    """Reject prose, including paragraphs with inline math."""
    if not text or line.get("wmode") or tuple(line["dir"]) != (1, 0):
        return False
    return all(word in _FUNCTIONS for word in re.findall(r"[^\W\d_]{3,}", text))


def _math(line, text):
    """A math face alone is weak evidence for a single label or number."""
    if _SYMBOLS.search(text):
        return True
    return any(_MATH_FONT.match(span["font"].split("+")[-1].replace(" ", ""))
               for span in line["spans"])


def _fraction(rule, lines, size):
    """A short rule centered between two closely spaced rows of glyphs."""
    if not 0.2 * size < rule.width < 15 * size or rule.height > 0.15 * size:
        return False
    above = below = False
    for line in lines:
        box = fitz.Rect(line["bbox"])
        if abs(box.x0 + box.x1 - rule.x0 - rule.x1) > 0.5 * size or box.width > rule.width + 1:
            continue
        above |= -0.2 * size <= rule.y0 - box.y1 <= 0.8 * size
        below |= -0.2 * size <= box.y0 - rule.y1 <= 0.8 * size
    return above and below


def _numbers(ink, box, others, size):
    """Collect separate equation numbers. Reject other nearby text."""
    numbers = []
    for line, text in others:
        if not text:
            continue
        rect = fitz.Rect(line["bbox"])
        if box.intersects(rect):
            return None
        # A caption, table row or continuation of the same sentence may
        # be split across PDF lines. Ignore padding when checking the row.
        overlap = min(rect.y1, ink.y1) - max(rect.y0, ink.y0)
        if overlap > 0.5 * min(rect.height, size):
            if not _NUMBER.fullmatch(text):
                return None
            numbers.extend(line["spans"])
    return numbers


def _paths_in(box, drawings):
    """Return the enclosed paths, or None if a drawing crosses the edge."""
    paths = []
    for drawing in drawings:
        path = fitz.Rect(drawing["rect"])
        # A fraction bar often has zero height before adding the pen width.
        width = max(0.05, (drawing.get("width") or 0) / 2)
        ink = path + (-width, -width, width, width)
        if box.intersects(ink):
            if not box.contains(ink):
                return None
            paths.append(drawing)
    return paths


def extract_equations(page, drawings, blocks, images, links, settings):
    """Remove only the lines and paths fully accounted for by each crop."""
    if page.rotation or settings["ocr"] == 2 or settings["ignore_images"]:
        return drawings, blocks, []
    lines = [(ln, _text(ln)) for block in blocks for ln in block["lines"]]
    candidates = [(ln, text) for ln, text in lines if _candidate(ln, text)]
    if not candidates:
        return drawings, blocks, []
    size = median(max(span["size"] for span in line["spans"]) for line, _ in candidates)
    if size <= 0:
        return drawings, blocks, []
    # PDF writers often emit the numerator, denominator and operators as
    # unrelated blocks. Group nearby fragments before interpreting a rule.
    graph = rectangle_connections([line["bbox"] for line, _ in candidates], 0.9 * size, 0.45 * size)
    used = set()
    pictures: list[dict] = []
    for group in graph_bfs(graph):
        parts = [candidates[i] for i in sorted(group)]
        marked = any(_math(line, text) for line, text in parts)
        if len(parts) == 1 and not re.search(r"[=∑∏∫∬∭√∈∉≠≈≤≥]", parts[0][1]):
            continue
        if not marked and (not drawings or len(parts) < 2):
            continue
        members = [line for line, _ in parts]
        dx, dy = size * 0.4, size * 0.22
        content = fitz.Rect(bounds(members))
        box = content + (-dx, -dy, dx, dy)
        if not page.rect.contains(box) or box.height > page.rect.height / 3:
            continue
        if any(box.intersects(item["bbox"]) for items in (images, pictures, links) for item in items):
            continue
        ids = {id(line) for line in members}
        others = ((ln, t) for ln, t in lines if id(ln) not in ids)
        numbers = _numbers(content, box, others, size)
        if numbers is None:
            continue
        paths = _paths_in(box, drawings)
        if paths is None:
            continue
        if not marked and not any(_fraction(fitz.Rect(d["rect"]), members, size) for d in paths):
            continue
        extractor = ImagesExtractor(page, ImageSettings.from_settings(settings))
        image = extractor.clip_page_to_dict(
            box, clip_image_res_ratio=settings["clip_image_res_ratio"], keep_text=True
        )
        image["description"] = "Displayed equation"
        pictures.append(image)
        # Word's inline picture sets the baseline at its bottom. Raise the
        # editable number to its original baseline alongside the equation.
        for span in numbers:
            span["baseline_shift"] = max(0, box.y1 - span["origin"][1])
        used.update(ids)
        consumed = {id(path) for path in paths}
        drawings = [d for d in drawings if id(d) not in consumed]
    if not pictures:
        return drawings, blocks, []
    remaining = []
    for block in blocks:
        keep = [ln for ln in block["lines"] if id(ln) not in used]
        if keep:
            remaining.append({**block, "lines": keep, "bbox": bounds(keep)})
    return drawings, remaining, pictures
