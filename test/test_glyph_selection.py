"""Links and rules select physical glyphs while preserving logical text order."""

from io import BytesIO
from itertools import permutations

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.common.share import RectType
from pdf2docx.shape.Shape import Fill, Hyperlink
from pdf2docx.text.Char import Char
from pdf2docx.text.Line import Line
from pdf2docx.text.Lines import Lines
from pdf2docx.text.TextSpan import TextSpan


def link(box, uri="https://example.org/"):
    return Hyperlink({"type": RectType.HYPERLINK.value, "bbox": box, "uri": uri})


def make_span(order, horizontal=True):
    span = TextSpan({"font": "Arial"})
    for c, pos in zip("abcd", order):
        x = pos * 10
        box = (x, 0, x + 10, 12) if horizontal else (0, x, 12, x + 10)
        span.add(Char({"c": c, "bbox": box}))
    return span


@pytest.mark.parametrize("horizontal", [False, True])
def test_selections_follow_physical_positions_in_any_text_order(horizontal):
    target = link((10, 0, 30, 12) if horizontal else (0, 10, 12, 30))
    for order in permutations(range(4)):
        span = make_span(order, horizontal)
        parts = span.split(target, horizontal)
        assert "".join(part.text for part in parts) == "abcd"
        assert [ch for part in parts for ch in part.chars] == span.chars
        assert not span.style
        for part in parts:
            assert part.bbox == part.cal_bbox()
            for glyph in part.chars:
                assert bool(part.style) == (order["abcd".index(glyph.c)] in (1, 2))
        assert all(bool(a.style) != bool(b.style) for a, b in zip(parts, parts[1:]))


@pytest.mark.parametrize("compact", [False, True])
def test_no_glyph_hit_keeps_text_and_bounds(compact):
    span = make_span(range(4))
    if compact:
        span.compact()
    line = Line()
    line.add(span)
    lines = Lines([line])
    target = link((0, 0, 5, 12))
    assert span.split(target) == [span]
    assert not lines.parse_text_format(target)
    assert line.spans[0] is span and line.text == "abcd"
    assert span.parent is line and span.bbox == fitz.Rect(0, 0, 40, 12)
    if compact:
        assert span.split(link(span.bbox)) == [span]


def test_rejected_decoration_does_not_split_an_existing_run():
    span = make_span(range(4))
    assert span.split(link((10, 0, 30, 12), "")) == [span]
    assert not span.style


@pytest.mark.parametrize("horizontal", [False, True])
def test_thin_rule_and_link_have_different_cross_axis_requirements(horizontal):
    span = make_span((3, 2, 1, 0), horizontal)
    box = (10, 11, 30, 12) if horizontal else (11, 10, 12, 30)
    assert span.split(link(box), horizontal) == [span]
    parts = span.split(Fill({"bbox": box, "color": 0}), horizontal)
    assert [p.text for p in parts] == ["a", "bc", "d"]
    assert parts[1].style[0]["type"] == RectType.UNDERLINE.value


def links(source, mode):
    output = BytesIO()
    with Converter(stream=source) as converter:
        if mode == "batch":
            converter.convert_batched(output, batch_size=1)
        elif mode == "layout":
            converter.parse()
            stored = converter.store()
            converter.restore(stored)
            converter.make_docx(output)
        else:
            converter.convert(output)
    return [(h.text, h.address) for p in Document(output).paragraphs for h in p.hyperlinks]


@pytest.mark.parametrize("mode", ["direct", "batch", "layout"])
def test_link_padding_cannot_capture_the_row_above(mode):
    with fitz.open() as pdf:
        page = pdf.new_page(width=320, height=200)
        page.insert_text((36, 60), "ALPHA", fontsize=12)
        page.insert_text((36, 77), "BRAVO", fontsize=12)
        box = page.search_for("BRAVO")[0] + (0, -1, 0, 0)
        assert box.intersects(page.search_for("ALPHA")[0])
        page.insert_link({"kind": fitz.LINK_URI, "from": box, "uri": "https://example.org/"})
        data = pdf.tobytes()
    assert links(data, mode) == [("BRAVO", "https://example.org/")]


@pytest.mark.parametrize("mode", ["direct", "batch", "layout"])
def test_three_successive_links_in_one_right_to_left_span(mode):
    # Link the middle first, then the right and left parts of the same run.
    words = ("ילד", "רץ", "טוב")
    uris = [f"https://example.org/{i}" for i in range(3)]
    with fitz.open() as pdf:
        page = pdf.new_page(width=450, height=260)
        page.insert_htmlbox(
            fitz.Rect(20, 20, 410, 120),
            f'<div dir="rtl" style="font-size:20pt">{"".join(words)}</div>',
        )
        line = page.get_text("rawdict")["blocks"][0]["lines"][0]
        chars = [c for span in line["spans"] for c in span["chars"]]
        for i in (1, 0, 2):
            target = fitz.Rect()
            for c in chars:
                if c["c"] in words[i]:
                    target |= c["bbox"]
            page.insert_link({"kind": fitz.LINK_URI, "from": target, "uri": uris[i]})
        data = pdf.tobytes()
    assert links(data, mode) == list(zip(words, uris))
