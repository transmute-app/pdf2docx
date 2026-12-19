"""Guard degenerate drawing geometry without changing normal shape grouping."""

from pathlib import Path

import pytest

from pdf2docx import Converter
from pdf2docx.common.share import RectType
from pdf2docx.shape.Shape import Fill, Hyperlink
from pdf2docx.shape.Shapes import Shapes


@pytest.mark.parametrize(
    "bounds",
    [
        (10, 10, 10, 10),
        (25, 10, 25, 30),
        (5, 80, 55, 80),
        (20, 40, 20.01, 50),
    ],
)
def test_preserve_zero_area_shapes(bounds):
    pair = [Fill({"bbox": bounds}) for _ in range(2)]
    assert set(Shapes._merge_shapes(pair)) == set(pair)


def test_merge_adjacent_fills_preserves_links_and_other_colors():
    left = Fill({"bbox": (0, 10, 30, 20)})
    right = Fill({"bbox": (30, 10, 60, 20)})
    highlight = Fill({"bbox": (10, 10, 40, 20), "color": 0xFFFF00})
    link = Hyperlink(
        {
            "bbox": (5, 10, 50, 20),
            "type": RectType.HYPERLINK.value,
            "uri": "https://example.org",
        }
    )
    result = Shapes._merge_shapes([left, right, highlight, link])
    assert len(result) == 3
    assert link in result and highlight in result
    assert (0, 10, 60, 20) in [tuple(s.bbox) for s in result]


def test_keep_disjoint_fills():
    fills = [Fill({"bbox": (x, 10, x + 10, 20)}) for x in (0, 100)]
    assert set(Shapes._merge_shapes(fills)) == set(fills)


def test_style_candidates_keep_input_order_and_deduplicate_references():
    raw = {"type": RectType.HYPERLINK.value, "bbox": (1, 1, 80, 13)}
    first = Hyperlink({**raw, "uri": "https://example.org/first"})
    second = Hyperlink({**raw, "uri": "https://example.org/second"})
    for a, b in ((first, second), (second, first)):
        assert list(Shapes([a, b, a]).text_style_shapes) == [a, b]


def test_repeated_layout_with_underlined_links_is_stable():
    source = Path(__file__).parent / "samples" / "demo-table-align-borders.pdf"
    with Converter(source) as pdf:
        initial = pdf.parse().store()
        assert initial == pdf.parse().store()
