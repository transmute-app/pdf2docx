"""Text partitions should not clone discarded glyphs or detach source elements."""

import pymupdf as fitz
import pytest

from pdf2docx.common.share import RectType
from pdf2docx.shape.Shape import Fill
from pdf2docx.text.Char import Char
from pdf2docx.text.Line import Line
from pdf2docx.text.TextSpan import TextSpan


@pytest.fixture
def source():
    span = TextSpan({"font": "Arial", "style": [{"type": RectType.UNDERLINE.value, "color": 12}]})
    for i, c in enumerate("abcdef"):
        span.add(Char({"c": c, "bbox": (i * 10, 0, i * 10 + 10, 15)}))
    line = Line()
    line.add(span)
    return line, span


def test_split_shares_glyphs_without_traversing_them(source, monkeypatch):
    line, span = source

    def unexpected(*_):
        pytest.fail("copying all glyphs before replacing the list")

    monkeypatch.setattr(Char, "__deepcopy__", unexpected, raising=False)
    fill = Fill({"color": 0xFFFF00, "bbox": (20, 0, 40, 15)})
    left, middle, right = span.split(fill)
    assert [part.text for part in (left, middle, right)] == ["ab", "cd", "ef"]
    assert [len(part.style) for part in (left, middle, right)] == [1, 2, 1]
    assert middle.style[-1]["type"] == RectType.HIGHLIGHT.value
    assert middle.chars[0] is span.chars[2]
    assert left.parent is middle.parent is right.parent is None
    middle.style[0]["color"] = 42
    left.chars.clear()
    assert span.style[0]["color"] == right.style[0]["color"] == 12
    assert span.text == "abcdef" and span.parent is line


def test_clip_keeps_only_selected_geometry(source, monkeypatch):
    line, span = source

    def unexpected(*_):
        pytest.fail("partial clipping should not deepcopy discarded glyphs")

    monkeypatch.setattr(Char, "__deepcopy__", unexpected, raising=False)
    clipped = span.intersects(fitz.Rect(17, 0, 44, 15))
    assert clipped.text == "cd"
    assert tuple(clipped.bbox) == (20, 0, 40, 15)
    assert clipped.parent is None and span.parent is line
    assert clipped.chars is not span.chars and clipped.chars[0] is span.chars[2]
    clipped.style.clear()
    assert span.style


def test_full_copy_still_has_independent_descendants(source):
    line, span = source
    clone = line.intersects(fitz.Rect(-1, -1, 66, 16))
    copied = clone.spans[0]
    assert copied.parent is clone and clone.spans.parent is clone
    assert copied.chars[0] is not span.chars[0]
    copied.chars[0].c = "z"
    assert clone.text == "zbcdef" and line.text == "abcdef"


def test_failing_deepcopy_cannot_break_parent_chain(source):
    line, span = source

    class Metadata:
        def __deepcopy__(self, memo):
            assert span.parent is line
            raise ValueError("metadata")

    span.metadata = Metadata()
    with pytest.raises(ValueError, match="metadata"):
        span.copy()
    assert span.parent is line and line.spans[0] is span
