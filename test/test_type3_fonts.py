"""Keep valid Type 3 glyph boxes and repair absurd heights before layout."""

from copy import deepcopy
from io import BytesIO
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
import pytest

from pdf2docx import Converter
from pdf2docx.page.RawPageFitz import RawPageFitz


def type3_line():
    return {
        "dir": (1, 0),
        "bbox": (5, 20, 30, 141),
        "spans": [
            {"font": "Helvetica", "bbox": (5, 12, 10, 22)},
            {
                "font": "Type3 (12 0 R)",
                "size": 10, "ascender": 0.8, "descender": -0.2,
                "bbox": (10, 20, 30, 141),
                "chars": [
                    {"c": "A", "bbox": (10, 20, 20, 140), "origin": (10, 20)},
                    {"c": "B", "bbox": (20, 21, 30, 141), "origin": (20, 21)},
                ],
            },
        ],
    }


def test_type3_repair_keeps_individual_baselines_and_horizontal_positions():
    line = type3_line()
    RawPageFitz._repair_type3_bounds(line)
    span = line["spans"][1]
    assert [c["bbox"] for c in span["chars"]] == [(10, 12, 20, 22), (20, 13, 30, 23)]
    assert span["bbox"] == (10, 12, 30, 23)
    assert line["bbox"] == (5, 12, 30, 23)


@pytest.mark.parametrize("overrides", [
    {"font": "Arial"}, {"bbox": (10, 10, 30, 21)}, {"chars": []},
    {"ascender": 0}, {"descender": 0.5}, {"size": 0},
])
def test_do_not_repair_other_metrics(overrides):
    line = type3_line()
    line["spans"][1].update(overrides)
    before = deepcopy(line)
    RawPageFitz._repair_type3_bounds(line)
    assert line == before


def test_vertical_writing_does_not_use_horizontal_metrics():
    line = type3_line()
    line["dir"] = (0, -1)
    before = deepcopy(line)
    RawPageFitz._repair_type3_bounds(line)
    assert line == before


def test_korean_headings_are_separate_editable_lines():
    source = Path(__file__).parent / "samples" / "demo-text-unnamed-fonts.pdf"
    output = BytesIO()
    with Converter(source) as converter:
        converter.convert(output)
    doc = Document(output)
    paragraphs = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    assert "사업방법서" in paragraphs[0]
    assert paragraphs[1] == "업방법서"
    assert "보험종목" in paragraphs[2]
    assert "보험기간" in paragraphs[3]
    assert not any(
        spacing.get(qn("w:line")) == "0"
        for spacing in doc.element.body.iter(qn("w:spacing"))
    )
