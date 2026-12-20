"""Recognize consecutive manuscript line numbers before column detection."""

import re

import pymupdf as fitz


_NUMBER = re.compile(r"[1-9][0-9]{0,4}")


def _pair(row):
    """Read a separate marker or one joined to the prose by a wide space."""
    if len(row) == 2:
        marker, body = sorted(row, key=lambda line: line.bbox.x0)
        return marker.raw_text.strip(), marker.bbox, body
    if len(row) != 1:
        return None
    line = row[0]
    match = re.match(r"([1-9][0-9]{0,4})\s+(\S.*)", line.raw_text)
    if not match:
        return None
    chars = [char for span in line.spans for char in span.chars]
    if len(chars) != len(line.raw_text):
        return None
    box = fitz.Rect(line.bbox)
    box.x1 = chars[match.end(1) - 1].bbox.x1
    content = fitz.Rect(line.bbox)
    content.x0 = chars[match.start(2)].bbox.x0
    body = line.intersects(content)
    if body.raw_text != match[2]:
        return None
    return match[1], box, body


def separate_line_numbers(page):
    """Remove a verified page-wide sequence, returning its first number.

    Be conservative even when enabled. Ruled rows, multiple columns, ordinary
    numbered lists and partial sequences should keep their original content.
    """
    if len(page.blocks) < 3 or page.blocks.floating_image_blocks:
        return None
    if any(not line.is_horizontal_text or line.image_spans for line in page.blocks):
        return None

    numbers: list[int] = []
    bodies, lefts, rights = [], [], []
    for row in page.blocks.group_by_rows(factor=0.55):
        pair = _pair(row)
        if not pair:
            return None
        label, box, body = pair
        if (not _NUMBER.fullmatch(label) or box.x1 > page.width / 5
                or body.bbox.x0 - box.x1 < 8 or body.first_strong_direction != "ltr"):
            return None
        number = int(label)
        if number > 32768 or (numbers and number != numbers[-1] + 1):
            return None
        numbers.append(number)
        lefts.append(box.x0)
        rights.append(box.x1)
        bodies.append(body)

    if len(numbers) < 3 or min(max(lefts) - min(lefts), max(rights) - min(rights)) > 2:
        return None
    if sum(b.bbox.width >= page.width / 3 for b in bodies) < len(bodies) / 2:
        return None
    # Reject table rules and labels captured from figures in the margin.
    gutter = fitz.Rect(0, bodies[0].bbox.y0, min(b.bbox.x0 for b in bodies), bodies[-1].bbox.y1)
    if max(rights) > gutter.x1 - 8 or any(s.bbox.intersects(gutter) for s in page.shapes):
        return None
    page.blocks.reset(bodies)
    return numbers[0]
