"""Inspect the emitted drawing operators for each kind of debug overlay."""

import pymupdf as fitz
import pytest

from pdf2docx.common.Element import Element
from pdf2docx.image.ImageBlock import ImageBlock
from pdf2docx.image.ImageSpan import ImageSpan
from pdf2docx.shape.Shape import Fill
from pdf2docx.table.Cell import Cell
from pdf2docx.table.TableBlock import TableBlock
from pdf2docx.text.TextBlock import TextBlock
from pdf2docx.text.TextSpan import TextSpan


BOX = (10, 10, 80, 90)


def draw(cls, *args, **kwargs):
    if cls is TableBlock:
        item = TableBlock({"rows": [{"cells": [{"bbox": BOX}, None]}]})
    else:
        item = cls().update_bbox(BOX)
    with fitz.open() as doc:
        page = doc.new_page()
        item.plot(page, *args, **kwargs)
        return page.get_drawings()


@pytest.mark.parametrize("cls", [Element, ImageBlock, ImageSpan, Fill, Cell, TableBlock, TextSpan, TextBlock])
def test_elements_accept_the_same_debug_options(cls):
    stroke = (0.2, 0.4, 0.1)
    fill = (0.5, 0.6, 1)
    paths = draw(cls, stroke=stroke, width=1.25, dashes="[2 4] 0", fill=fill)
    assert len(paths) == (3 if cls in (ImageBlock, ImageSpan) else 1)
    rectangle, = [path for path in paths if path["fill"] is not None]
    assert tuple(rectangle["rect"]) == pytest.approx(BOX)
    assert rectangle["fill"] == pytest.approx(fill)
    for path in paths:
        assert path["color"] == pytest.approx(stroke)
        assert path["width"] == pytest.approx(1.25)
        assert path["dashes"].replace(" ", "") == "[24]0"


@pytest.mark.parametrize("cls", [ImageSpan, Fill, TextSpan])
def test_original_positional_and_keyword_color_calls_still_match(cls):
    color = (0, 1, 0)
    for paths in (draw(cls, color), draw(cls, color=color)):
        for path in paths:
            assert (path["color"] or path["fill"]) == color


@pytest.mark.parametrize("cls", [TextSpan, Fill])
def test_outline_does_not_fill_the_text_without_a_fill_requested(cls):
    path, = draw(cls, stroke=(1, 0, 0), width=1)
    assert path["fill"] is None
    assert path["color"] == (1, 0, 0)


def test_existing_debug_defaults_are_preserved():
    paths = draw(ImageBlock)
    assert len(paths) == 3
    assert all(p["color"] == (1, 0, 0) and p["width"] == 0.5 for p in paths)
    text, = draw(TextBlock)
    assert text["color"] == (0, 0, 1)
    assert text["dashes"].replace(" ", "") == "[33]0"
    table, = draw(TableBlock)
    assert table["color"] == (0, 0, 0) and table["width"] == 0.5
