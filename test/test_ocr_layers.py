"""Select text using PDF paint information, not overlap with other spans."""

from io import BytesIO
from pathlib import Path

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.page.RawPageFitz import RawPageFitz


def mixed():
    with fitz.open() as pdf:
        page = pdf.new_page()
        page.insert_text((40, 60), "Visible")
        page.insert_text((89, 60), "Hidden", render_mode=3)
        page.insert_text((40, 120), "Layer A", render_mode=3)
        page.insert_text((40, 120), "Layer B")
        return pdf.tobytes()


@pytest.mark.parametrize("mode, expected", [
    (0, ["Visible", "Layer B"]), (2, ["Hidden", "Layer A"]),
])
@pytest.mark.parametrize("sort", [False, True])
@pytest.mark.parametrize("batched", [False, True])
def test_same_line_and_overlapping_text(mode, expected, sort, batched, tmp_path):
    out = tmp_path / "mixed.docx"
    with Converter(stream=mixed()) as converter:
        convert = converter.convert_batched if batched else converter.convert
        convert(out, ocr=mode, sort=sort)
    assert [p.text for p in Document(out).paragraphs if p.text] == expected


def text(blocks):
    return [
        "".join(c["c"] for c in span["chars"])
        for block in blocks for line in block["lines"] for span in line["spans"]
    ]


def test_strokes_opacity_and_clipping_paths():
    with fitz.open() as pdf:
        page = pdf.new_page()
        page.insert_text((30, 50), "Stroke", render_mode=1)
        page.insert_text((30, 75), "Faint", fill_opacity=0.1)
        page.insert_text((30, 100), "Invisible", fill_opacity=0)
        page.insert_text((30, 125), "Clip only", render_mode=7)
        page.insert_text((30, 150), "Paint and clip", render_mode=4)
        raw = RawPageFitz(page)
        assert text(raw._preprocess_text(ocr=0)) == ["Stroke", "Faint", "Paint and clip"]
        assert text(raw._preprocess_text(ocr=2)) == ["Invisible"]


def test_filtered_geometry_and_no_trace_pass(monkeypatch):
    with fitz.open(stream=mixed()) as pdf:
        page = pdf[0]
        monkeypatch.setattr(page, "get_texttrace", lambda: pytest.fail("redundant trace pass"))
        for mode in (0, 2):
            for block in RawPageFitz(page)._preprocess_text(ocr=mode):
                line, = block["lines"]
                span, = line["spans"]
                assert block["bbox"] == line["bbox"] == span["bbox"]


def test_zero_width_span_does_not_require_an_area_ratio():
    class Page:
        def get_text(self, *args, **kwargs):
            point = (10, 10, 10, 10)
            span = {"alpha": 0, "char_flags": 0, "font": "Example", "bbox": point}
            return {"blocks": [{"lines": [{"bbox": point, "spans": [span]}]}]}

    assert RawPageFitz(Page())._preprocess_text(ocr=0) == []
    assert RawPageFitz(Page())._preprocess_text(ocr=2)[0]["bbox"] == (10, 10, 10, 10)


def test_existing_scan_keeps_only_ocr_text_when_requested():
    sample = Path(__file__).parent / "samples" / "demo-text-hidden.pdf"
    output = BytesIO()
    with Converter(sample) as converter:
        converter.convert(output, ocr=2)
    document = Document(output)
    assert "Presenting" in "".join(document.element.body.itertext())
    assert not document.element.body.xpath(".//w:drawing")
