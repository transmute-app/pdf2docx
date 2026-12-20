"""Keep tab indexes consistent with the tenth-point grid used for line boxes."""

from docx import Document
import pytest

from pdf2docx.text.Line import Line
from pdf2docx.text.TextBlock import TextBlock


def fragment(label, pos, *, vertical=False, reverse=False, row=45):
    start, end = (pos - 15, pos) if reverse else (pos, pos + 15)
    box = (row, start, row + 12, end) if vertical else (start, row, end, row + 12)
    sign = -1 if reverse else 1
    direction = (0, sign) if vertical else (1, 0)
    return Line({"dir": direction, "spans": [{"text": label, "bbox": box, "size": 11}]})


@pytest.mark.parametrize("vertical", [True, False])
@pytest.mark.parametrize("reverse", [True, False])
def test_fractional_origin_does_not_hide_the_tab(vertical, reverse):
    # 494.4 - 226.3 is just below 268.1 in binary floating point.
    points = (494.4, 226.3) if reverse else (226.3, 494.4)
    block = TextBlock({"right_to_left": reverse and not vertical})
    block.add([fragment(label, pos, vertical=vertical, reverse=reverse)
               for label, pos in zip(["Value", "(1)"], points)])
    block.lines.parse_tab_stop(5)
    assert block.tab_stops == [268.1]
    assert [line.tab_stop for line in block.lines] == [0, 1]
    p = Document().add_paragraph()
    for line in TextBlock(block.store()).lines:
        line.make_docx(p)
    assert p.text == "Value\t(1)"


def test_recompute_tabs_clears_previously_used_stop():
    block = TextBlock()
    block.add([fragment("A", 15), fragment("B", 50)])
    block.lines.parse_tab_stop(5)
    assert block.lines[1].tab_stop == 1
    block.lines.parse_tab_stop(25)
    assert block.lines[1].tab_stop == 0


def test_second_row_can_skip_a_fractional_tab():
    block = TextBlock()
    block.add([fragment("A", 226.3), fragment("B", 302.2),
               fragment("C", 226.3, row=68), fragment("D", 494.4, row=68)])
    block.lines.parse_tab_stop(5)
    assert block.tab_stops == [75.9, 268.1]
    assert [line.tab_stop for line in block.lines] == [0, 1, 0, 2]
