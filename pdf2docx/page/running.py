"""Conservative, opt-in recognition of repeated page-edge text."""

from collections import Counter
from itertools import chain
from math import ceil
import re

import pymupdf as fitz

from ..common.share import snap_direction
from ..errors import checkpoint
from ..shape.Shape import Stroke
from ..text.Line import Line


_NUMBER = re.compile(
    r"(?P<prefix>(?:page|p\.|seite|página|pagina|页|第)\s*|[-–—]\s*)?"
    r"(?P<number>[0-9]{1,7})"
    r"(?P<suffix>\s*(?:(?:of|/)\s*[0-9]+|页|[-–—]))?",
    re.IGNORECASE,
)


def _key(label, index):
    # Require a constant page-number offset, including front matter.
    match = _NUMBER.fullmatch(label)
    if match:
        return (match["prefix"], int(match["number"]) - index, match["suffix"])
    return label


def _band(lines, index, width, height, hidden, role):
    """A running title and its number often occupy separate PDF text lines."""
    top = role == "header"
    edge = min(lines, key=lambda l: l["bbox"][1] if top else -l["bbox"][3])
    _, y0, _, y1 = edge["bbox"]
    middle = (y0 + y1) / 2
    members = sorted((line for line in lines if line["bbox"][1] <= middle <= line["bbox"][3]),
                     key=lambda l: l["bbox"][0])
    if len(members) > 3:
        return None
    signature = []
    items: list[tuple[str, tuple[float, ...]]] = []
    for line in members:
        x0, y0, x1, y1 = line["bbox"]
        distance = y1 if top else height - y0
        if distance > min(80, height * 0.12) or y1 - y0 > 24:
            return None
        text = "".join(s["text"] for s in line["spans"] if (s["alpha"] == 0) == hidden)
        label = " ".join(text.split())
        if not label or len(label) > 140:
            return None
        if items and x0 - items[-1][1][2] < 12:
            return None
        # Choose the nearest anchor to allow right-aligned or centered
        # numbers to grow from one digit to two.
        anchors = (x0, (x0 + x1 - width) / 2, x1 - width)
        alignment, offset = min(enumerate(anchors), key=lambda a: abs(a[1]))
        signature.append((_key(label, index), round(distance / 3), alignment, round(offset / 6)))
        items.append((label, tuple(line["bbox"])))
    return (role, tuple(signature), round(width), round(height)), items


def _candidates(page, hidden):
    if page.rotation:
        return
    raw = page.get_text("dict", flags=fitz.TEXT_MEDIABOX_CLIP | fitz.TEXT_CID_FOR_UNKNOWN_UNICODE)
    lines = [line for block in raw["blocks"] for line in block["lines"]
             if snap_direction(line["dir"]) == (1, 0) and not line["wmode"]]
    if len(lines) < 2:
        return
    for role in ("header", "footer"):
        band = _band(lines, page.number, page.rect.width, page.rect.height, hidden, role)
        if band:
            yield band


def _number_positions(key, items, centers):
    """Also match a changing page number centered inside a narrow margin box.

    The existing edge anchors handle left- and right-aligned counters. If
    their center is fixed as digits are added, reuse the first edge anchor.
    """
    role, signature, width, height = key
    adjusted = []
    for (label, distance, side, offset), (_, box) in zip(signature, items):
        if isinstance(label, tuple):
            center = round((box[0] + box[2]) / 2)
            identity = role, width, height, label, distance, center
            side, offset = centers.setdefault(identity, (side, offset))
        adjusted.append((label, distance, side, offset))
    return role, tuple(adjusted), width, height


def find_running_text(pdf, indexes, settings):
    """Use the complete selection, even for batches and worker segments."""
    if settings["headers_footers"] == "off":
        return {}
    indexes = list(indexes)
    if len(indexes) < 2:
        return {}
    counts: Counter[tuple] = Counter()
    centers: dict[tuple, tuple[int, int]] = {}
    candidates = {}
    for index in indexes:
        checkpoint()
        try:
            matches = [(_number_positions(key, items, centers), items)
                       for key, items in _candidates(pdf[index], settings["ocr"] == 2)]
        except (RuntimeError, ValueError):
            # The regular page pass reports extraction errors with the
            # caller's page recovery policy. Uncertain text stays in place.
            continue
        counts.update(key for key, _ in matches)
        candidates[index] = matches
    threshold = max(2, ceil(0.6 * len(indexes)))
    # Books and proceedings can alternate an author and title. Both
    # sides must have a repeated pattern before accepting either parity.
    by_side = Counter((index % 2, key) for index, pairs in candidates.items() for key, _ in pairs)
    samples = Counter(index % 2 for index in indexes)
    regular = {key for (side, key), count in by_side.items()
               if count >= max(2, ceil(0.75 * samples[side]))}
    alternating = {key[0] for key in regular
                   if any(other[0] == key[0] and other != key for other in regular)}
    return {
        index: {key[0]: match for key, match in items
                if counts[key] >= threshold or (key in regular and key[0] in alternating)}
        for index, items in candidates.items()
    }


def _bitmap_rule(line):
    """Some chart clips turn a straight rule into a narrow RGB strip."""
    if len(line.spans) != 1 or not line.image_spans:
        return None
    image = line.image_spans[0]
    if (image.height > 32 or image.width > 8192 or len(image.image) > 65536
            or not image.image.startswith(b"\x89PNG")):
        return None
    pix = fitz.Pixmap(image.image)
    if pix.n != 3 or pix.width < 16:
        return None
    samples = pix.samples
    total = 0.0
    for y in range(pix.height):
        # Preserve all nonuniform or colored strips as artwork. Only allow
        # tiny antialiased end caps outside the uniform center.
        row = samples[y * pix.stride:(y + 1) * pix.stride]
        pixel = row[12:15]
        if pixel * (pix.width - 8) != row[12:-12] or len(set(pixel)) != 1:
            return None
        total += 1 - pixel[0] / 255
    width = line.bbox.height * total / pix.height
    return (width, 0) if width >= 0.25 else None


def _nearby_rule(raw, rect):
    """Only move an isolated horizontal separator adjacent to the label."""
    for item in chain(raw.shapes, raw.blocks):
        box = item.bbox
        if box.width < 0.6 * raw.width or box.height > 3:
            continue
        above = rect.y0 >= box.y1
        gap = rect.y0 - box.y1 if above else box.y0 - rect.y1
        if not 0 <= gap <= 4:
            continue
        if isinstance(item, Stroke) and item.horizontal:
            width, color = item.width, item.color
        elif isinstance(item, Line) and item.image_spans:
            measured = _bitmap_rule(item)
            if not measured:
                continue
            width, color = measured
        else:
            continue
        if any(isinstance(s, Stroke) and s.vertical and s.bbox.intersects(box) for s in raw.shapes):
            continue
        return item, {"width": width, "color": color, "gap": gap, "above": above,
                      "left": box.x0, "right": box.x1}
    return None, None


def _isolated_row(raw, role, matches):
    row = []
    rect = fitz.Rect()
    for label, bounds in matches:
        candidates = [b for b in raw.blocks if b.is_horizontal_text and not b.image_spans
                      and all(abs(x - y) <= 1 for x, y in zip(bounds, b.bbox))
                      and " ".join(b.raw_text.split()) == label]
        if len(candidates) != 1:
            return None
        row.append(candidates[0])
        rect |= candidates[0].bbox
    # Leave grid cells, links, rules and decorated labels in the body.
    if any(shape.bbox.y0 <= rect.y1 and shape.bbox.y1 >= rect.y0 for shape in raw.shapes):
        return None
    # A wide figure with overlaid text can depend on the adjacent title
    # and its separator to keep the figure's label grid intact.
    for image in raw.blocks.floating_image_blocks:
        box = image.bbox
        # A full-page background can include the decorations behind a
        # printed number. Keep it in place while moving the isolated text.
        margin = box.y0 if role == "header" else raw.height - box.y1
        if (margin <= 0.03 * raw.height and box.width >= 0.9 * raw.width
                and box.height >= 0.8 * raw.height and box.contains(rect)
                and any(_NUMBER.fullmatch(label) for label, _ in matches)):
            continue
        distance = box.y0 - rect.y1 if role == "header" else rect.y0 - box.y1
        if (box.width >= 0.6 * raw.width and distance < 16
                and sum(bool(b.raw_text) and box.intersects(b.bbox) for b in raw.blocks) >= 10):
            return None
    gap = max(8, 0.6 * rect.height)
    item, rule = _nearby_rule(raw, rect)
    other = (b.bbox for b in raw.blocks if b.bbox and b not in row and b is not item)
    if role == "header":
        isolated = all(box.y0 >= rect.y1 + gap for box in other)
    else:
        isolated = all(box.y1 <= rect.y0 - gap for box in other)
    return (row, item, rule) if isolated else None


def _fit_numbered_row(row):
    """Keep a long label and its counter apart under font substitution.

    Compare the printed width with a standard Latin sans-serif face. Only
    narrow a label if the expected overrun would consume its tab gap.
    """
    if len(row) != 2:
        return
    left, right = row
    if _NUMBER.fullmatch(left.raw_text.strip()):
        title = right
    elif _NUMBER.fullmatch(right.raw_text.strip()):
        title = left
    else:
        return
    if (len(title.raw_text) < 16 or not title.raw_text.isascii()
            or any(s.char_spacing or s.text_scale > 1 for s in title.spans)):
        return
    estimated = sum(fitz.get_text_length(s.text, fontname="hebo" if s.flags & 16 else "helv",
                                         fontsize=s.size) for s in title.spans)
    gap = right.bbox.x0 - left.bbox.x1
    if estimated <= title.bbox.width + gap - 4:
        return
    scale = max(0.75, title.bbox.width / estimated)
    for span in title.spans:
        span.text_scale = min(span.text_scale, scale)


def separate_running_text(raw, page, matches, mode):
    """Only remove an exact, isolated row after PDF cleanup and font mapping."""
    rows, rules = {}, {}
    labels = set()
    for role, items in matches.items():
        result = _isolated_row(raw, role, items)
        if result:
            row, item, rule = result
            rows[role] = row
            labels.update(row)
            if rule:
                labels.add(item)
                rules[role] = rule
    remaining = [b for b in raw.blocks if b not in labels]
    if not labels or not any(b.bbox for b in remaining):
        return
    raw.blocks.reset(remaining)
    if rules:
        raw.shapes.reset([s for s in raw.shapes if s not in labels])
    if mode == "word":
        page.running_rules = rules
        page.running = rows
        for role, row in rows.items():
            _fit_numbered_row(row)
            setattr(page, role, "\t".join(line.raw_text for line in row))


def reserve_margins(page, margin):
    """Keep Word's margin content out of the body text area."""
    left, right, top, bottom = margin
    for role, row in page.running.items():
        rule = page.running_rules.get(role)
        reserve = 1
        if rule:
            reserve += rule["width"] + rule["gap"]
        if role == "header":
            top = max(top, max(line.bbox.y1 for line in row) + reserve)
        else:
            bottom = max(bottom, page.height - min(line.bbox.y0 for line in row) + reserve)
    return left, right, top, bottom
