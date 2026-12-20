"""Detect ruled tables continued across a PDF page boundary."""

from dataclasses import dataclass
from itertools import accumulate

from ..errors import checkpoint


@dataclass(frozen=True)
class TableEdge:
    """Lightweight signature that doesn't keep an earlier page alive."""

    page: int
    width: float
    height: float
    columns: tuple[float, ...]
    header: tuple[str, ...] | None

    def follows(self, previous, header):
        """Require adjacent source pages of matching size with aligned grid lines."""
        return (previous is not None and self.page == previous.page + 1
                and (not header or not self.header or header == self.header)
                and abs(self.width - previous.width) <= 2
                and abs(self.height - previous.height) <= 2
                and len(self.columns) == len(previous.columns)
                and all(abs(a - b) <= 2 for a, b in zip(self.columns, previous.columns)))


def _header(table):
    """Recognize simple labels with distinct emphasis or a numeric body.

    Never discard a row with nested content, images, spans or empty cells.
    """
    if len(table) < 2:
        return None
    row = table[0]
    if any(not cell or tuple(cell.merged_cells) != (1, 1) or
           any(not block.is_text_block for block in cell.blocks) for cell in row):
        return None
    names = tuple(cell.text.strip() for cell in row)
    if len(set(names)) < 2 or not all(any(c.isalpha() for c in name) for name in names):
        return None
    if any(c.isdigit() for name in names for c in name):
        return None
    spans = [span for cell in row for block in cell.blocks
             for line in block.lines for span in line.spans]
    for span in spans:
        if not hasattr(span, "flags"):
            return None
        if any("uri" in style or "target_page" in style for style in span.style):
            return None
    if ((spans and all(span.flags & 16 for span in spans))
            or any(cell.bg_color is not None for cell in row)
            or any(any(c.isdigit() for c in (cell.text or "")) for cell in table[1])):
        return names
    return None


def table_edge(page, *, first):
    """Match only a ruled grid at the very start or end of the reading order."""
    index = 0 if first else -1
    if not page.sections:
        return None
    section = page.sections[index]
    if len(section) != 1 or not section[0].blocks:
        return None
    table = section[0].blocks[index]
    if not table.is_lattice_table_block or table.num_cols < 2:
        return None
    margin = table.bbox.y0 if first else page.height - table.bbox.y1
    if margin > min(90, page.height * 0.15):
        return None
    widths = table._column_widths()
    if not widths:
        return None
    edges = tuple(accumulate(widths, initial=table.bbox.x0))
    return TableEdge(page.id, page.width, page.height, edges, _header(table))


def _part(record, start=0, skip=0):
    return {
        "page_index": record["page_index"],
        "bbox": record["bbox"].copy(),
        "row_start": start,
        "row_end": start + len(record["rows"]) - skip,
        "skipped_header": bool(skip),
    }


def _append(first, other, skip):
    offset = len(first["rows"])
    if "parts" not in first:
        first["parts"] = [_part(first)]
    first["parts"].append(_part(other, offset, skip))
    first["rows"].extend(other["rows"][skip:])
    first["nested_tables"].extend(
        {**child, "row_index": child["row_index"] + offset - skip}
        for child in other["nested_tables"]
    )


class TableCollector:
    """Accumulate extracted rows while retaining the original source locations."""

    def __init__(self):
        self.records = []
        self.previous = None
        self.header = None

    def add(self, page, records):
        checkpoint()
        if not records:
            self.previous = self.header = None
            return
        first = table_edge(page, first=True)
        last = table_edge(page, first=False)
        continued = first is not None and first.follows(self.previous, self.header)
        if continued:
            skip = int(self.header is not None and first.header == self.header)
            _append(self.records[-1], records[0], skip)
            self.records.extend(records[1:])
        else:
            self.records.extend(records)
        if not continued or len(records) > 1:
            self.header = last.header if last is not None else None
        self.previous = last
