"""Print-driver glyphs with vastly different nominal and visible sizes."""

from copy import deepcopy
from io import BytesIO

from docx import Document
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.font.scaled import ScaledFont, repair_scaled_text, scaled_font


def oversized_font():
    """A tiny nominal point size with a 20-em downward writing grid."""
    builder = FontBuilder(1000, isTTF=True)
    names = [".notdef", "A", "B"]
    builder.setupGlyphOrder(names)
    builder.setupCharacterMap({ord("A"): "A", ord("B"): "B"})
    glyphs = {}
    for glyph in names:
        pen = TTGlyphPen(None)
        if glyph != ".notdef":
            pen.moveTo((0, -16000))
            pen.lineTo((0, 4000))
            pen.lineTo((14500, 4000))
            pen.lineTo((14500, -16000))
            pen.closePath()
        glyphs[glyph] = pen.glyph()
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics({glyph: (20000, 0) for glyph in names})
    builder.setupHorizontalHeader(ascent=4000, descent=-16000)
    builder.setupNameTable({"familyName": "Print", "styleName": "Regular",
                            "fullName": "Print", "psName": "Print"})
    builder.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=4000, usWinDescent=16000)
    builder.setupPost()
    builder.setupMaxp()
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()


def source():
    with fitz.open() as pdf:
        page = pdf.new_page(width=310, height=230)
        page.insert_font(fontname="Printed", fontbuffer=oversized_font())
        for y in (65, 80):
            for i, letter in enumerate("ABAB"):
                point = fitz.Point(50 + 11 * i, y)
                page.insert_text(point, letter, fontname="Printed", fontsize=0.5,
                                 morph=(point, fitz.Matrix(1, 0, 0, -1, 0, 0)))
        page.insert_text((50, 140), "Body text", fontsize=11)
        return pdf.tobytes()


@pytest.mark.parametrize("mode", ["regular", "restored", "batched", "worker"])
def test_nominal_half_point_text_should_be_ten_points(mode):
    output = BytesIO()
    with Converter(stream=source()) as converter:
        if mode == "restored":
            converter.parse()
            layout = converter.store()
            line = layout["pages"][0]["sections"][0]["columns"][0]["blocks"][0]["lines"][0]
            assert line["bbox"] == pytest.approx((50, 57, 93, 67))
            converter.restore(layout)
            converter.make_docx(output)
        elif mode == "batched":
            converter.convert_batched(output)
        else:
            converter.convert(output, multi_processing=mode == "worker", cpu_count=1)
    doc = Document(output)
    assert not doc.tables
    runs = [r for p in doc.paragraphs for r in p.runs if r.text.strip()]
    assert [(r.text.strip(), r.font.size.pt) for r in runs] == [
        ("ABAB", 10), ("ABAB", 10), ("Body text", 11),
    ]


@pytest.mark.parametrize("attr, value", [
    ("descent", -250), ("ascent", 15000), ("advanceWidthMax", 1000),
])
def test_both_axes_and_inverted_vertical_extents_are_required(attr, value):
    with TTFont(BytesIO(oversized_font())) as font:
        assert scaled_font(font) == ScaledFont(16, 4, 20)
        setattr(font["hhea"], attr, value)
        assert scaled_font(font) is None


def part(x, *, y=50, color=0, size=0.5, direction=(1, 0), origin=True):
    box = (x, y - 0.1, x + 10, y + 0.4)
    char = {"bbox": box, "c": "A"}
    if origin:
        char["origin"] = (x, y)
    span = {"bbox": box, "font": "Subset+Print", "size": size, "color": color,
            "chars": [char]}
    return {"spans": [span], "dir": direction, "bbox": box}


def test_group_spacing_and_color_boundaries_without_crossing_rows_or_columns():
    block = {"lines": [part(20), part(35, color=255), part(46, color=255),
                       part(80), part(20, y=65), part(24, y=65)]}
    repair_scaled_text([block], {"Print": ScaledFont(16, 4, 20)})
    first, *others = block["lines"]
    assert first["bbox"] == (20, 42, 56, 52)
    assert [("".join(c["c"] for c in span["chars"]), span["color"]) for span in first["spans"]] == [
        ("A ", 0), ("AA", 255),
    ]
    assert len(others) == 3


@pytest.mark.parametrize("opts", [
    {"size": 10}, {"size": 0}, {"direction": (0, 1)}, {"origin": False},
])
def test_unrelated_runs_are_not_resized_or_merged(opts):
    block = {"lines": [part(20, **opts), part(31, **opts)]}
    before = deepcopy(block)
    repair_scaled_text([block], {"Print": ScaledFont(16, 4, 20)})
    assert block == before


@pytest.mark.parametrize("flipped", [True, False])
def test_normal_or_already_corrected_boxes_stay_in_place(flipped):
    line = part(20)
    span = line["spans"][0]
    box = (20, 42, 30, 52) if flipped else (20, 49.6, 30, 50.1)
    span["bbox"] = line["bbox"] = span["chars"][0]["bbox"] = box
    before = deepcopy(line)
    repair_scaled_text([{"lines": [line]}], {"Print": ScaledFont(16, 4, 20)})
    assert line == before
