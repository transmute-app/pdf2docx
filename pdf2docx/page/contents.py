"""Replace printed dots in linked contents rows with editable tab leaders."""

from itertools import groupby
import re


_NUMBER = re.compile(r"(?:\d{1,6}|[ivxlcdmIVXLCDM]{1,10})$")
_DOTS = ".·…․‥"


def bounds(items):
    """Bounds of raw text blocks, lines, spans or individual glyphs."""
    if len(items) == 1:
        return items[0]["bbox"]
    boxes = [item["bbox"] for item in items]
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def _dotted_path(drawing, left, right, baseline):
    if drawing["type"] not in ("s", "fs", "f"):
        return False
    x0, y0, x1, y1 = drawing["rect"]
    if abs(x0 - left) > 10 or abs(x1 - right) > 10 or abs(y0 - baseline) > 3 or y1 - y0 > 2:
        return False
    items = drawing["items"]
    if len(items) >= 5:
        # Some producers paint each dot as a tiny filled rectangle.
        return all(item[0] == "re" and item[1][2] - item[1][0] <= 2 for item in items)
    if len(items) != 1 or items[0][0] != "l" or (drawing.get("width") or 0) > 2:
        return False
    parts = (drawing.get("dashes") or "").partition("]")[0].lstrip("[ ").split()
    try:
        ink, gap = map(float, parts)
    except ValueError:
        return False
    return 0 <= ink <= 3 and 0 < gap <= 8


def glyph_runs(chars):
    """Group consecutive glyphs by their source span, retaining font and style."""
    for _, group in groupby(chars, key=lambda pair: id(pair[0])):
        items = list(group)
        glyphs = [char for _, char in items]
        span = items[0][0]
        box = bounds(glyphs) if all("bbox" in c for c in glyphs) else span["bbox"]
        yield {**span, "chars": glyphs, "bbox": box, "origin": glyphs[0]["origin"]}


def _entry(lines, drawings):
    # Restrict recognition to one horizontal row and a trailing page number.
    if not lines or any(tuple(line["dir"]) != (1, 0) or line.get("tab_leader") for line in lines):
        return None
    spans = [span for line in lines for span in line["spans"]]
    chars = [(span, char) for span in spans for char in span["chars"]]
    text = "".join(char["c"] for _, char in chars)
    if not chars or len(text) != len(chars):
        return None
    tail = "".join(c["c"] for s in lines[-1]["spans"] for c in s["chars"])
    match = _NUMBER.search(tail.rstrip())
    if not match:
        return None
    start = len(text) - len(tail) + match.start()
    end = start + len(match[0])
    label = text[:start].rstrip(_DOTS + " \t")
    dots = sum(c in _DOTS for c in text[len(label):start])
    if dots < 5:
        label = text[:start].rstrip()
    if not label.strip():
        return None
    before = chars[len(label)-1][1]
    number = chars[start][1]
    left, right = before["bbox"][2], number["bbox"][0]
    baseline = before["origin"][1]
    if right - left < 24 or any(abs(span["origin"][1] - baseline) > 3 for span in spans):
        return None
    path = next((d for d in drawings if _dotted_path(d, left, right, baseline)), None)
    if dots < 5 and path is None:
        return None
    # A tab is a separate run so a link on the title or number keeps its own bounds.
    tab = {**before, "c": "\t", "origin": (left, baseline),
           "bbox": (left, before["bbox"][1], right, before["bbox"][3])}
    runs = [*glyph_runs(chars[:len(label)]), *glyph_runs([(chars[len(label)-1][0], tab)]),
            *glyph_runs(chars[start:end])]
    return runs, path


def contents_leaders(blocks, drawings, links):
    """Recognize a wide page jump with a text or vector leader before table detection."""
    links = [link for link in links if "target_page" in link and link["bbox"][2] - link["bbox"][0] > 48]
    if not links:
        return blocks, drawings
    lines = [line for block in blocks for line in block["lines"]]
    entries: dict[int, dict | None] = {}
    replaced: set[int] = set()
    for link in links:
        x0, y0, x1, y1 = link["bbox"]
        row = [line for line in lines if id(line) not in entries
               and x0-2 <= line["bbox"][0] and line["bbox"][2] <= x1+2
               and y0 <= (line["bbox"][1] + line["bbox"][3]) / 2 <= y1]
        row.sort(key=lambda line: line["bbox"][0])
        result = _entry(row, drawings)
        if result is None:
            continue
        spans, path = result
        entries[id(row[0])] = {**row[0], "spans": spans, "tab_leader": True, "bbox": bounds(spans)}
        for line in row[1:]:
            entries[id(line)] = None
        if path is not None:
            replaced.add(id(path))
    if not entries:
        return blocks, drawings
    result = []
    for block in blocks:
        lines = [entries.get(id(line), line) for line in block["lines"]]
        kept = [line for line in lines if line is not None]
        if kept:
            result.append({**block, "lines": kept, "bbox": bounds(kept)})
    return result, [path for path in drawings if id(path) not in replaced]
