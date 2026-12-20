"""Use native Word paragraph direction and complex-script font settings."""

from io import BytesIO
from zipfile import ZipFile

from docx import Document
from docx.oxml.ns import qn
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.common import docx
from pdf2docx.common.share import RectType
from pdf2docx.text.TextBlock import TextBlock
from pdf2docx.text.TextSpan import TextSpan


def page_bytes(rows, *, copies=1):
    with fitz.open() as doc:
        for _ in range(copies):
            page = doc.new_page(width=450, height=320)
            for i, (direction, value, right) in enumerate(rows):
                page.insert_htmlbox(
                    fitz.Rect(20, 20+i*24, right, 64+i*24),
                    f'<div dir="{direction}" style="font-size:14pt">{value}</div>',
                )
        return doc.tobytes()


def paragraphs(out):
    return [p for p in Document(out).paragraphs if p.text.strip()]


@pytest.mark.parametrize("mode", ["direct", "layout", "batch", "workers"])
def test_horizontal_indents_start_at_right_edge(tmp_path, mode):
    labels = ("מילים בשורה הראשונה", "מילים בשורה השנייה", "מילים בשורה השלישית")
    data = page_bytes([
        ("rtl", labels[0], 410), ("rtl", labels[1], 430), ("rtl", labels[2], 430),
    ], copies=2)
    out = tmp_path / "indents.docx"
    with Converter(stream=data) as pdf:
        if mode == "layout":
            pdf.convert(out)
            other = tmp_path / "restored.docx"
            with Converter(stream=data) as fresh:
                fresh.restore(pdf.store())
                fresh.make_docx(other)
            with ZipFile(out) as a, ZipFile(other) as b:
                assert a.read("word/document.xml") == b.read("word/document.xml")
        elif mode == "batch":
            pdf.convert_batched(out, batch_size=1)
        else:
            pdf.convert(out, multi_processing=mode == "workers", cpu_count=2)
    result = paragraphs(out)
    assert len(result) == 2
    for p in result:
        assert " ".join(p.text.split()) == " ".join(labels)
        assert len(p._p.xpath("./w:pPr/w:bidi")) == 1
        # Word interprets 'left' as the start edge for a bidi paragraph.
        assert p._p.xpath("./w:pPr/w:jc/@w:val") == ["left"]
        assert p.paragraph_format.first_line_indent.pt == pytest.approx(20, abs=0.1)
        assert p.paragraph_format.left_indent.pt == pytest.approx(1, abs=0.1)
        assert p._p.xpath(".//w:rPr/w:rtl")


def test_opposite_edges_keep_independent_directions():
    data = page_bytes([("ltr", "Invoice", 430), ("rtl", "ירושלים", 430), ("ltr", "שלום עולם", 430)])
    out = BytesIO()
    with Converter(stream=data) as pdf:
        pdf.convert(out)
    first, right, left = paragraphs(out)
    assert [p.text for p in (first, right, left)] == ["Invoice", "ירושלים", "שלום עולם"]
    assert not first._p.xpath("./w:pPr/w:bidi")
    assert not first._p.xpath(".//w:rPr/w:rtl")
    assert right._p.xpath("./w:pPr/w:bidi") and left._p.xpath("./w:pPr/w:bidi")
    assert right._p.xpath("./w:pPr/w:jc/@w:val") == ["left"]
    assert left._p.xpath("./w:pPr/w:jc/@w:val") == ["right"]


@pytest.mark.parametrize("value,direction", [
    ("نص", True), ("שָׁלוֹם!", True), ("2026", False), ("English", False),
    ("中文", False), ("2026. דו״ח", True),
])
def test_first_strong_character_determines_paragraph_direction(value, direction):
    # Stored layouts have spans with text instead of per-glyph data.
    block = TextBlock({"lines": [{"spans": [{"text": value, "bbox": (10, 10, 80, 30)}]}]})
    assert block._starts_rtl() is direction


@pytest.mark.parametrize("value,rtl", [
    ("مرحبا", True), ("סיכום", True), ("سنة 2026", True), ("עברית + English", False),
])
def test_mixed_script_font_settings_and_hyperlink(value, rtl):
    p = Document().add_paragraph()
    span = TextSpan({"text": value, "font": "Arial", "size": 12.5, "flags": 18,
                     "style": [{"type": RectType.HYPERLINK.value, "uri": "https://example.org"}]})
    span.make_docx(p)
    props, = p._p.xpath("./w:hyperlink/w:r/w:rPr")
    assert bool(props.xpath("./w:rtl")) == rtl
    assert props.xpath("./w:rFonts/@w:cs") == ["Arial"]
    assert props.xpath("./w:szCs/@w:val") == ["25"]
    assert props.xpath("./w:bCs") and props.xpath("./w:iCs")
    assert p._p.xpath("./w:hyperlink/w:r/w:t/text()") == [value]


@pytest.mark.parametrize("value", ["Arabic", 1, None, []])
def test_invalid_saved_paragraph_direction(value):
    with pytest.raises(ValueError, match="direction"):
        TextBlock({"right_to_left": value})


@pytest.mark.parametrize("label", ["דוח 2026", "تقرير 2026"])
def test_year_matches_the_surrounding_text_size(label):
    out = BytesIO()
    with Converter(stream=page_bytes([("rtl", label, 430)])) as pdf:
        pdf.convert(out)
    paragraph, = paragraphs(out)
    assert paragraph.text == label
    for run in paragraph.runs:
        assert run._r.xpath("./w:rPr/w:szCs/@w:val") == ["28"]
        if run.text.strip().isnumeric():
            assert run.font.rtl is None


def test_direction_property_order():
    p = Document().add_paragraph()
    for _ in range(2):
        docx.reset_paragraph_format(p)
        docx.set_rtl_paragraph(p)
    assert [e.tag for e in p._p.pPr] == [
        qn(f"w:{name}") for name in
        ("widowControl", "autoSpaceDE", "autoSpaceDN", "bidi", "spacing", "ind")
    ]
