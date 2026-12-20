"""A common overlap must not split a tight paragraph into separate lines."""

import pytest

from pdf2docx.layout.Blocks import Blocks
from pdf2docx.text.Line import Line


def line(text, x, y, vertical=False):
    bbox = (x, y, x + 25, y + 12)
    if vertical:
        bbox = (y, x, y + 12, x + 25)
    return Line(
        {
            "dir": (0, -1) if vertical else (1, 0),
            "spans": [{"bbox": bbox, "text": text, "size": 10}],
        }
    )


def paragraphs(lines):
    return [block.text for block in Blocks(lines)._join_lines_vertically(1.5)]


@pytest.mark.parametrize("vertical", [True, False])
def test_same_row_fragments_do_not_split_a_tight_paragraph(vertical):
    lines = [
        line(label, 10 + col * 30, pos, vertical)
        for pos, labels in [(10, "ABC"), (22.5, "DEF"), (48, "GHI")]
        for col, label in enumerate(labels)
    ]
    assert paragraphs(lines) == ["ABCDEF", "GHI"]


def test_overlapping_font_boxes_allow_a_zero_gap():
    lines = [line(str(i), 20, pos) for i, pos in enumerate([20, 29, 38, 50, 72])]
    assert paragraphs(lines) == ["0123", "4"]


def test_regular_line_height_and_real_paragraph_gap():
    lines = [line(str(i), 20, pos) for i, pos in enumerate([20, 35, 50, 80, 95])]
    assert paragraphs(lines) == ["012", "34"]


def test_single_and_empty_inputs():
    assert paragraphs([]) == []
    assert paragraphs([line("heading", 10, 20)]) == ["heading"]


@pytest.mark.parametrize("vertical", [False, True])
@pytest.mark.parametrize("first", [0.8, 2.7])
def test_tied_interline_gaps_prefer_the_repeated_cluster(first, vertical):
    # The formula page of ArtifexSoftware/pdf2docx#360 mixes two regular
    # gaps with smaller deviations in the same paragraph. The first tied
    # value can be either one, depending on the preceding fragment.
    second = 2.7 if first == 0.8 else 0.8
    y = 12
    lines = [line("A", 10, y, vertical)]
    for letter, gap in zip("BCDEFGHIJ", [first, second, first, second, 2.6, 2.4, 2.5, 9, 2.6]):
        y += 12 + gap
        lines.append(line(letter, 10, y, vertical))
    assert paragraphs(lines) == ["ABCDEFGH", "IJ"]


def test_unique_gaps_keep_the_existing_first_distance():
    lines = [line(str(i), 20, pos) for i, pos in enumerate([20, 32, 47, 62.1])]
    assert paragraphs(lines) == ["01", "2", "3"]
