"""Recover characters from named glyphs when the PDF has no Unicode mapping."""

from collections import defaultdict
from typing import NamedTuple

import pymupdf as fitz
from fontTools.agl import toUnicode  # type: ignore[import-untyped]


# TeX extension fonts provide distinct sizes of the same math operator.
_MATH = {"summation", "integral", "product", "union", "intersection", "contourintegral"}


class Glyph(NamedTuple):
    text: str
    vertical: tuple[float, float] | None = None


def _display_bounds(font, gid, glyph):
    """Measure the actual ink below a TeX display operator's origin, in ems."""
    name = glyph.partition(".")[0]
    if not name.endswith("display") or name.removesuffix("display") not in _MATH:
        return None
    mupdf = fitz.mupdf
    try:
        unit = mupdf.FzMatrix(1, 0, 0, 1, 0, 0)
        path = font.this.fz_outline_glyph(gid, unit)
        if not path:
            return None
        box = mupdf.fz_bound_path(path, mupdf.FzStrokeState(None), unit)
    except (RuntimeError, ValueError, TypeError, AttributeError, mupdf.FzErrorBase):
        return None
    # Limit geometry changes to tall glyphs that hang below the baseline.
    if -0.25 <= box.y1 <= 0.25 and 1.1 <= box.y1 - box.y0 <= 2.5:
        return -box.y1, -box.y0
    return None


def _unicode(name: str) -> str:
    base = name.partition(".")[0]
    for suffix in ("display", "text"):
        if base.removesuffix(suffix) in _MATH:
            base = base.removesuffix(suffix)
            break
    # Adobe glyph names can describe a sequence. Reject partial matches
    # instead of dropping any unrecognized components of a ligature.
    parts = [toUnicode(key) for key in base.split("_")]
    return "".join(parts) if all(s and s.isprintable() and '\ufffd' not in s for s in parts) else ""


def _face(name: str) -> str:
    # Resource names can have a subset prefix and spaces in place of dashes.
    return name.split("+")[-1].replace(" ", "").replace("-", "").casefold()


def _read_names(doc, xref, glyphs, cache):
    missing = [gid for gid in glyphs if (xref, gid) not in cache]
    if not missing:
        return
    data = doc.extract_font(xref)[3]
    font = fitz.Font(fontbuffer=data) if data else None
    for gid in missing:
        glyph = font.this.fz_get_glyph_name2(gid) if font and gid < font.glyph_count else ""
        cache[xref, gid] = Glyph(_unicode(glyph), _display_bounds(font, gid, glyph))


def _recover(page, spans, cache, operators):
    faces: dict[str, set[int]] = defaultdict(set)
    for xref, _, _, font, *_ in page.get_fonts():
        if (name := _face(font)):
            faces[name].add(xref)
    # A span with the CID flag may contain ordinary Unicode as well. Require
    # a missing mapping in the paint trace at the same font and origin.
    wanted = {span["font"] for span in spans if faces[_face(span["font"])]}
    if not wanted:
        return
    trace: dict[tuple[str, tuple], set[int]] = {
        (span["font"], tuple(c["origin"])): set()
        for span in spans if span["font"] in wanted for c in span["chars"]
    }
    for run in page.get_texttrace():
        if run["font"] not in wanted:
            continue
        for value, gid, origin, _ in run["chars"]:
            marks = trace.get((run["font"], tuple(origin)))
            if marks is not None:
                marks.add(gid if value == 0xFFFD else -1)

    by_face: dict[str, dict[int, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for span in spans:
        name = span["font"]
        if name not in wanted:
            continue
        for char in span["chars"]:
            gids = trace.get((name, tuple(char["origin"])))
            if not gids or -1 in gids or char.get("synthetic"):
                continue
            # Arabic shaping may place two distinct glyphs at one point.
            # Disambiguate only when the CID is itself an observed glyph id.
            if len(gids) == 1:
                gid, = gids
            elif len(char["c"]) == 1 and ord(char["c"]) in gids:
                gid = ord(char["c"])
            else:
                continue
            if gid > 0:
                by_face[_face(name)][gid].append(char)

    for face, glyphs in by_face.items():
        # Duplicate font resources are common in form XObjects. Two
        # different subsets may use the same GID for different letters.
        for xref in faces[face]:
            _read_names(page.parent, xref, glyphs, cache)
        for gid, chars in glyphs.items():
            values = {cache[xref, gid] for xref in faces[face]}
            texts = {g.text for g in values}
            if len(texts) != 1 or "" in texts:
                continue
            text, = texts
            vertical = next(iter(values)).vertical if len(values) == 1 else None
            for char in chars:
                char["c"] = text
                if vertical:
                    operators[id(char)] = vertical


def recover_glyphs(page, blocks, cache=None):
    """Use embedded glyph names only for spans with unmapped character IDs."""
    spans = [span for block in blocks for line in block["lines"] for span in line["spans"]
             if span.get("char_flags", 0) & fitz.mupdf.FZ_STEXT_UNICODE_IS_CID]
    if not spans:
        return
    operators: dict[int, tuple[float, float]] = {}
    try:
        _recover(page, spans, {} if cache is None else cache, operators)
    except (RuntimeError, ValueError, TypeError, IndexError, KeyError, AttributeError,
            OverflowError, fitz.mupdf.FzErrorBase):
        # Missing font programs and malformed subsets must not discard a page.
        return

    if operators:
        for block in blocks:
            for line in block["lines"]:
                _place_operator(line, operators)


def _place_operator(line, operators):
    """Align a standalone operator with its equation before paragraph grouping."""
    if len(line["spans"]) != 1 or tuple(line.get("dir", ())) != (1, 0) or line.get("wmode"):
        return
    span, = line["spans"]
    if len(span["chars"]) != 1 or span["size"] <= 0:
        return
    char, = span["chars"]
    vertical = operators.get(id(char))
    if not vertical:
        return
    # Retain the original horizontal advance to preserve neighboring columns.
    top, bottom = vertical
    y = char["origin"][1]
    x0, _, x1, _ = char["bbox"]
    size = span["size"]
    line["bbox"] = span["bbox"] = char["bbox"] = (x0, y + top * size, x1, y + bottom * size)
    span["size"] = size * (bottom - top)
