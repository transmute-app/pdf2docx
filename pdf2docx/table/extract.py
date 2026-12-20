"""Optional location and caption information for extracted tables."""

import re
from statistics import median
from typing import Literal, TypedDict


class NestedTable(TypedDict):
    """A child table and the zero-based cell containing it."""

    row_index: int
    column_index: int
    table: "ExtractedTable"


class TablePart(TypedDict):
    """Original extent and half-open row range in a joined table."""

    page_index: int
    bbox: list[float]
    row_start: int
    row_end: int
    skipped_header: bool


class _Joined(TypedDict, total=False):
    parts: list[TablePart]


class ExtractedTable(_Joined):
    """A detected table in displayed PDF page coordinates, measured in points."""

    page_index: int
    bbox: list[float]
    kind: Literal["lattice", "stream"]
    title: str | None
    rows: list[list[str | None]]
    nested_tables: list[NestedTable]


_UNIT = re.compile(r"^(?:units?|单位|單位)\s*[:：]", re.IGNORECASE)
_LABEL = re.compile(r"^(?:(?:table|tabla|tableau|tabelle)\b|表\s*\d)", re.IGNORECASE)


def _preceding(blocks, index, previous):
    if index:
        return reversed(blocks[max(0, index - 2):index])

    # A heading can be just outside a layout section when the number of
    # columns changes. Reject headings crossing into another column.
    box = blocks[index].bbox
    nearby = [
        block for block in previous
        if block.bbox.x0 >= box.x0 - 2 and block.bbox.x1 <= box.x1 + 2
        and 0 <= box.y0 - block.bbox.y1 <= 36
    ]
    nearby.sort(key=lambda b: b.bbox.y1, reverse=True)
    if len(nearby) > 1 and nearby[0].bbox.y0 < nearby[1].bbox.y1:
        return []
    return nearby[:2]


def _title(table, candidates):
    """Look for a short heading immediately above the table."""
    for candidate in candidates:
        if not candidate.is_text_block:
            return None
        rows = candidate.lines.group_by_physical_rows(sorted=True)
        if not rows or len(rows) > 2:
            return None
        # Some PDFs group the unit and the heading in one text block.
        if _UNIT.match(" ".join(line.raw_text for line in rows[-1]).strip()):
            rows.pop()
        if not rows:
            continue
        if len(rows) != 1:
            return None
        heading = rows[0]
        gap = table.bbox.y0 - heading.bbox.y1
        if not 0 <= gap <= 36:
            return None
        if heading.bbox.x1 <= table.bbox.x0 or heading.bbox.x0 >= table.bbox.x1:
            return None
        text = " ".join(" ".join(line.raw_text for line in heading).split())
        if not text or len(text) > 120:
            return None
        if _LABEL.match(text) or text.endswith((":", "：")):
            return text
        if text.endswith((".", "?", "!", "。", "？", "！")):
            return None

        # A heading can be centered, bold or larger than the first row.
        center = (table.bbox.x0 + table.bbox.x1) / 2
        if abs((heading.bbox.x0 + heading.bbox.x1) / 2 - center) <= table.bbox.width * 0.05:
            return text
        spans = [span for line in heading for span in line.spans
                 if hasattr(span, "size") and span.text.strip()]
        if spans and all(span.flags & 16 for span in spans):
            return text
        sizes = [span.size for cell in table[0] for block in cell.blocks
                 if block.is_text_block for line in block.lines for span in line.spans
                 if hasattr(span, "size") and span.text.strip()]
        if sizes and spans and median(s.size for s in spans) > median(sizes) * 1.15:
            return text
        return None
    return None


def selected_tables(blocks, include_stream):
    """Yield each outermost matching table with its local caption context.

    A figure or another grid alongside a ruled table can create a borderless
    layout table. If it is filtered out, its cells may still contain real
    grids. Once a table is included, its descendants stay in their cells.
    """
    for index, block in enumerate(blocks):
        if not block.is_table_block:
            continue
        if include_stream or block.is_lattice_table_block:
            yield blocks, index
            continue
        for row in block:
            for cell in row:
                yield from selected_tables(cell.blocks, include_stream)


def describe_table(page_index, blocks, index, previous) -> ExtractedTable:
    table = blocks[index]
    nested: list[NestedTable] = []
    for row_index, row in enumerate(table):
        for column_index, cell in enumerate(row):
            for child_index, child in enumerate(cell.blocks):
                if child.is_table_block:
                    nested.append({
                        "row_index": row_index,
                        "column_index": column_index,
                        "table": describe_table(page_index, cell.blocks, child_index, []),
                    })
    return {
        "page_index": page_index,
        "bbox": list(table.bbox),
        "kind": "lattice" if table.is_lattice_table_block else "stream",
        "title": _title(table, _preceding(blocks, index, previous)),
        "rows": table.text,
        "nested_tables": nested,
    }
