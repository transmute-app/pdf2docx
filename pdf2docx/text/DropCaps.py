"""Identify an oversized initial without treating its neighboring rows as duplicates."""

from itertools import pairwise

from .Line import Line


def split_initial(line, lines):
    """MuPDF can attach the initial to the last row alongside it.

    In that case the combined box also covers the earlier rows. Separate
    the oversized run before duplicate-line filtering can discard them.
    """
    if (not line.is_horizontal_text or line.bbox.height < 20 or len(line.spans) < 2
            or line.image_spans):
        return [line]
    first = line.spans[0]
    if len(first.text.strip()) > 3:
        return [line]
    rest = line.spans[1:]
    while rest and not rest[0].text.strip():
        rest = rest[1:]
    if not rest or first.bbox.height < 2 * max(span.bbox.height for span in rest):
        return [line]
    # Ordinary changes of size on the same baseline have no other
    # prose rows alongside the large glyph.
    if not any(other is not line and first.bbox.x1 <= other.bbox.x0
               and other.bbox.y1 <= rest[0].bbox.y0 + 2
               and other.bbox.y0 >= line.bbox.y0 - 2
               and other.bbox.x0 < line.bbox.x1 for other in lines):
        return [line]
    # Some PyMuPDF versions prepend a synthetic space to the text
    # instead of putting it in its own span.
    lead = rest[0]
    if lead.chars and lead.text.startswith(" "):
        lead.chars = lead.chars[len(lead.text) - len(lead.text.lstrip(" ")):]
        lead.update_bbox(lead.cal_bbox())
    parts = []
    for spans in ([first], rest):
        part = Line({"wmode": line.wmode})
        part.dir = line.dir
        part.add(spans)
        parts.append(part)
    return parts


def find_drop_caps(lines, column):
    """Find an isolated initial with several short rows wrapped around it."""
    left = column.working_bbox.x0
    caps = {}
    for initial in lines:
        if (not isinstance(initial, Line) or len(initial.spans) != 1
                or initial.bbox.height < 20 or not 0 <= initial.bbox.x0 - left <= 12
                or len(initial.raw_text) != 1 or not initial.raw_text.isupper()):
            continue
        box = initial.bbox
        # Skip linked initials, table decorations and reverse type.
        if any(box.intersects(shape.bbox) for shape in column.shapes):
            continue
        rows = sorted(
            (line for line in lines if isinstance(line, Line)
             and 0 <= line.bbox.x0 - box.x1 <= 12
             and box.y0 - 2 <= line.bbox.y0 < box.y1
             and line.bbox.y1 <= box.y1 + 2 and line.bbox.height <= box.height / 2),
            key=lambda line: line.bbox.y0,
        )
        if not 2 <= len(rows) <= 6:
            continue
        first = rows[0]
        height = first.bbox.height
        if (first in caps or first.bbox.y0 - box.y0 > height / 2
                or box.y1 - rows[-1].bbox.y1 > height
                or not first.raw_text[:1].islower()):
            continue
        if any(abs(row.bbox.x0 - first.bbox.x0) > 2 or len(row.raw_text) < 6 for row in rows):
            continue
        if any(not 0.7 * height <= b.bbox.y0 - a.bbox.y0 <= 1.8 * height
               for a, b in pairwise(rows)):
            continue
        caps[first] = (initial, len(rows))
    return caps
