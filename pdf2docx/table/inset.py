"""Separate a ruled inset from the two parent borders it shares."""

from collections import defaultdict

from ..common.share import RectType
from ..shape.Shape import Stroke
from .TableStructure import TableStructure


def _candidates(strokes, clearance):
    """Look for two or more equal-length rules starting at an inset corner."""
    horizontal = defaultdict(list)
    vertical = defaultdict(list)
    for stroke in strokes:
        if stroke.horizontal:
            horizontal[stroke.x0, stroke.x1].append(stroke)
        else:
            vertical[stroke.y0, stroke.y1].append(stroke)

    # A new column boundary to the immediate right of an existing one
    # is often the left cell margin of an inset grid. Require a complete
    # pair of row and column dividers with the same top-left endpoint.
    starts = defaultdict(list)
    for (top, bottom), lines in vertical.items():
        positions = {s.x0 for s in lines}
        if len(positions) < 2:
            continue
        left = min(positions)
        starts[round(left), round(top)].append((left, bottom, lines))

    for (start, right), rows in horizontal.items():
        ys = {s.y0 for s in rows}
        if len(ys) < 2:
            continue
        top = min(ys)
        for x in range(round(start) - 1, round(start) + 2):
            for y in range(round(top) - 1, round(top) + 2):
                for left, bottom, cols in starts.get((x, y), []):
                    if abs(start - left) > 1 or abs(cols[0].y0 - top) > 1:
                        continue
                    if max(ys) >= bottom - clearance or max(s.x0 for s in cols) >= right - clearance:
                        continue
                    yield (left, top, right, bottom), rows + cols


def split_inset(strokes, fills, settings):
    """Return a parsed parent table only if the child fits one real cell."""
    if len(strokes) < 8:
        return None
    clearance = settings["min_border_clearance"]
    for (left, top, right, bottom), child in _candidates(strokes, clearance):
        # Both shared borders must continue past the child. An ordinary
        # table has no such inset and must keep its existing merges.
        if not any(s.vertical and abs(s.x0 - right) <= 1 and s.y0 < top - clearance
                   and s.y1 >= bottom - 1 for s in strokes):
            continue
        if not any(s.horizontal and abs(s.y0 - bottom) <= 1 and s.x0 < left - clearance
                   and s.x1 >= right - 1 for s in strokes):
            continue

        excluded = set(child)
        outer = [s for s in strokes if s not in excluded]
        structure = TableStructure(outer, **settings).parse(fills)
        for i, row in enumerate(structure.cells):
            for j, cell in enumerate(row):
                if cell.is_merged:
                    continue
                box = cell.merged_bbox
                if not (clearance < left - box.x0 <= 12 and top - box.y0 > clearance
                        and abs(box.x1 - right) <= 1 and abs(box.y1 - bottom) <= 1):
                    continue
                _, lower, _, side = cell.borders
                if not lower.width or not side.width:
                    continue

                table = structure.to_table_block()
                target = table[i][j]
                for stroke in child:
                    stroke.type = RectType.BORDER
                    target.shapes.append(stroke)
                # The parent owns the two longer borders. Give its cell
                # clipped copies for the usual recursive lattice parser.
                for border, start in [(side, (box.x1, top)), (lower, (left, box.y1))]:
                    target.shapes.append(Stroke({
                        "start": start, "end": (box.x1, box.y1),
                        "width": border.width, "color": border.color,
                    }))
                return table
    return None
