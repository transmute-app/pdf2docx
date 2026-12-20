"""Keep short section labels inside borderless tables of amounts."""

import re

from ..common import constants
from ..common.share import is_list_item
from ..text.Line import Line
from ..text.Lines import Lines


_AMOUNT = re.compile(r"(?:[A-Z]{2,4}['’]?)?[-−+$(]?\d[\d,.]*[)%]?|[–—-]")
_YEAR = re.compile(r"(?:18|19|20|21)[0-9]{2}")
_UNIT = re.compile(r"[A-Z]{2,4}['’]?000")


def starts_statement(rows, index, gap):
    """Recognize a new set of year columns with currency units just below."""
    if gap < 2 * rows[index].bbox.height or index + 1 >= len(rows):
        return False
    years, units = rows[index], rows[index + 1]
    if min(len(years), len(units)) < 2 or units.bbox.y0 - years.bbox.y1 > years.bbox.height:
        return False
    headings = sorted(years, key=lambda line: line.bbox.x1)[-2:]
    amounts = sorted(units, key=lambda line: line.bbox.x1)[-2:]
    return all(isinstance(year, Line) and isinstance(unit, Line)
               and _YEAR.fullmatch(year.raw_text.strip()) and _UNIT.fullmatch(unit.raw_text.strip())
               and abs(year.bbox.x1 - unit.bbox.x1) <= 4 for year, unit in zip(headings, amounts))


def statement_label(rows, index):
    """Check that a solitary left-hand label continues the same numeric columns."""
    if not 0 < index < len(rows) - 1 or len(rows[index]) != 1:
        return False
    above, below = rows[index - 1], rows[index + 1]
    if len(above) < 2 or len(below) < 3:
        return False
    label = rows[index][0]
    if not isinstance(label, Line) or not label.is_horizontal_text or label.image_spans:
        return False
    text = label.raw_text.strip()
    if (not text or len(text) > 75 or text.endswith((".", "?", "!", "。"))
            or text.startswith(("· ", "- ")) or is_list_item(text[0], numbers=False)
            or not any(c.isalpha() for c in text)):
        return False
    box = label.bbox
    if (box.y0 - above.bbox.y1 > 1.5 * box.height
            or below.bbox.y0 - box.y1 > box.height
            or box.height > 1.25 * below.bbox.height):
        return False
    top = sorted(above, key=lambda b: b.bbox.x0)
    bottom = sorted(below, key=lambda b: b.bbox.x0)
    if (abs(box.x0 - bottom[0].bbox.x0) > 5
            or box.x1 > min(top[-2].bbox.x0, bottom[-2].bbox.x0) - 6):
        return False
    if any(not isinstance(t, Line) or not t.is_horizontal_text or t.image_spans
           for t in top + bottom):
        return False
    for a, b in zip(top[-2:], bottom[-2:]):
        if abs(a.bbox.x1 - b.bbox.x1) > 4:
            return False
        if any(not _AMOUNT.fullmatch(t.raw_text.strip()) for t in (a, b)):
            return False
    return any(c.isdigit() for item in top[-2:] + bottom[-2:] for c in item.raw_text)


def _grid(lines):
    """Add geometry for empty cells without adding text to the source blocks."""
    # Shaded cells can already be included in both the flow and shading passes.
    lines = Lines(list(dict.fromkeys(lines)))
    if any(not line.is_horizontal_text or line.image_spans or not line.raw_text for line in lines):
        return None
    cols = lines.group_by_columns()
    if not 3 <= len(cols) <= 20:
        return None
    rows = lines.group_by_rows(factor=constants.FACTOR_A_FEW)
    indices = {line: i for i, col in enumerate(cols) for line in col}
    geometry = list(lines)
    for row in rows:
        used = {indices[line] for line in row}
        if len(used) != len(row):
            return None
        for i, col in enumerate(cols):
            if i not in used:
                geometry.append(Line().update_bbox(
                    (col.bbox.x0, row.bbox.y0, col.bbox.x1, row.bbox.y1)))
    return Lines(geometry)


def join_statements(groups, labels):
    """Keep the original groups if the proposed table has ambiguous columns."""
    if not labels:
        return groups
    result = []
    start = 0
    for i, group in enumerate(groups):
        if i + 1 in labels and i + 1 < len(groups):
            continue
        if start == i:
            result.append(group)
        else:
            lines = list(groups[start])
            for j in range(start + 1, i + 1):
                lines.append(labels[j])
                lines.extend(groups[j])
            grid = _grid(lines)
            result.extend([grid] if grid else groups[start:i + 1])
        start = i + 1
    return result
