"""Repair tiny nominal sizes paired with oversized, inverted TrueType outlines."""

from typing import NamedTuple

from ..page.contents import bounds


class ScaledFont(NamedTuple):
    above: float
    below: float
    scale: float


def scaled_font(font) -> ScaledFont | None:
    """Some print drivers scale the outlines up and the text matrix down.

    The inverted vertical axis puts most of the glyph *below* the nominal
    baseline in font coordinates. Require extreme values on both axes so
    a tall accent or a long descender cannot trigger the repair on its own.
    """
    if "head" not in font or "hhea" not in font:
        return None
    units = font["head"].unitsPerEm
    metrics = font["hhea"]
    above, below = -metrics.descent, metrics.ascent
    advance = getattr(metrics, "advanceWidthMax", 0)
    if (units <= 0 or not above > 2 * below > 0
            or min(above, advance) < 4 * units):
        return None
    return ScaledFont(above / units, below / units, min(above + below, advance) / units)


def _resize(span, metrics: ScaledFont) -> bool:
    size = span["size"]
    chars = span["chars"]
    # Check that the extraction really used the tiny nominal line height.
    if (not chars or not 0 < size <= 2 or size * metrics.scale > 144
            or span["bbox"][3] - span["bbox"][1] > 2 * size
            or any(not c.get("origin") for c in chars)
            or chars[0]["origin"][1] - span["bbox"][1] > size * 0.5):
        return False
    for char in chars:
        x0, _, x1, _ = char["bbox"]
        y = char["origin"][1]
        char["bbox"] = (x0, y - size * metrics.above, x1, y + size * metrics.below)
    span["bbox"] = bounds(chars)
    span["size"] = size * metrics.scale
    span["ascender"] = metrics.above / metrics.scale
    span["descender"] = -metrics.below / metrics.scale
    return True


def _append(previous, line) -> bool:
    """Rejoin glyphs that the nominal size made look like separate lines."""
    left, right = previous["spans"][-1], line["spans"][0]
    last, first = left["chars"][-1], right["chars"][0]
    size = max(left["size"], right["size"])
    gap = right["bbox"][0] - left["bbox"][2]
    if (abs(last["origin"][1] - first["origin"][1]) > 0.08 * size
            or not -0.1 * size <= gap <= 1.25 * size):
        return False
    if (gap > 0.42 * size and (last["c"] + first["c"]).isascii()
            and not (last["c"].isspace() or first["c"].isspace())):
        _, y0, x1, y1 = last["bbox"]
        left["chars"].append({"origin": (x1, last["origin"][1]),
                              "bbox": (x1, y0, x1 + gap, y1), "c": " "})
        left["bbox"] = (*left["bbox"][:2], x1 + gap, left["bbox"][3])
    if all(left.get(k) == right.get(k) for k in ("font", "size", "color", "flags", "alpha", "char_flags")):
        left["chars"].extend(right["chars"])
        left["bbox"] = bounds((left, right))
        previous["spans"].extend(line["spans"][1:])
    else:
        previous["spans"].extend(line["spans"])
    previous["bbox"] = bounds((previous, line))
    return True


def repair_scaled_text(blocks, fonts: dict[str, ScaledFont]) -> None:
    """Only combine adjacent fragments on the same baseline in the same PDF block."""
    for block in blocks:
        lines: list[dict] = []
        previous = False
        for line in block["lines"]:
            repaired = 0
            if line.get("dir") == (1, 0) and not line.get("wmode"):
                for span in line["spans"]:
                    metrics = fonts.get(span["font"].split("+")[-1])
                    if metrics and _resize(span, metrics):
                        repaired += 1
            if repaired:
                line["bbox"] = bounds(line["spans"])
            complete = bool(repaired) and repaired == len(line["spans"])
            if not (previous and complete and _append(lines[-1], line)):
                lines.append(line)
            previous = complete
        block["lines"] = lines
