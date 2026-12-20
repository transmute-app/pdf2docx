"""Exercise URL annotations with and without PDF styling (upstream #369)."""

from io import BytesIO

from docx import Document
from docx.oxml.ns import qn
import pymupdf
import pytest

from pdf2docx import Converter
from pdf2docx.common.share import RectType
from pdf2docx.page.RawPageFitz import RawPageFitz
from pdf2docx.shape.Shape import Fill, Hyperlink
from pdf2docx.text.TextSpan import TextSpan


def link_pdf(decoration, text_color):
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text(
            (50, 100), "Read the guide and examples.", fontsize=18, color=text_color
        )
        rects = []
        for label in ["the guide", "examples"]:
            rect = page.search_for(label)[0]
            rects.append(rect)
            page.insert_link(
                {
                    "kind": pymupdf.LINK_URI,
                    "from": rect + (0, 0, 0, 2),
                    "uri": f"https://example.org/{label.replace(' ', '-')}?x=42&y=0",
                }
            )
            strip = (rect.x0, rect.y1 - 1.8, rect.x1, rect.y1 + 0.6)
            if decoration == "vector":
                page.draw_rect(strip, color=None, fill=(0, 0, 0.93), width=0)
            if decoration == "bitmap":
                image = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 80, 5), False)
                image.clear_with(40)
                page.insert_image(strip, stream=image.tobytes(), keep_proportion=False)
        if decoration == "vector":
            start, end = rects
            y = start.y1 - 0.8
            page.draw_bezier(
                (start.x0, y),
                (start.x0 + 30, y - 1),
                (end.x1 - 30, y + 1),
                (end.x1, y),
                color=(0, 0, 0.93),
                width=0.5,
            )
        return pdf.tobytes()


@pytest.mark.parametrize("batched", [False, True])
@pytest.mark.parametrize(
    ("decoration", "color", "expected"),
    [
        ("none", (0, 0, 0), "000000"),
        ("bitmap", (0, 0, 0), "000000"),
        ("vector", (0, 0, 0), "0000ED"),
        ("vector", (1, 0, 0), "FF0000"),
    ],
)
def test_hyperlink_runs(tmp_path, batched, decoration, color, expected):
    output = tmp_path / "report.docx" if batched else BytesIO()
    with Converter(stream=link_pdf(decoration, color)) as cv:
        if batched:
            cv.convert_batched(output)
        else:
            cv.convert(output, raw_exceptions=True)
    doc = Document(output)
    links = list(doc.element.body.iter(qn("w:hyperlink")))
    assert len(links) == 2
    for node, label in zip(links, ["the guide", "examples"]):
        assert node.getparent().tag == qn("w:p")
        assert node.find("w:r/w:t", node.nsmap).text == label
        assert node.find("w:r/w:rPr/w:color", node.nsmap).get(qn("w:val")) == expected
        assert len(node.findall("w:r/w:rPr/w:u", node.nsmap)) == 1
        target = doc.part.rels[node.get(qn("r:id"))].target_ref
        assert target == f"https://example.org/{label.replace(' ', '-')}?x=42&y=0"
    assert not doc.element.body.xpath(".//w:drawing")
    assert (
        "".join(t.text for t in doc.element.body.iter(qn("w:t")))
        == "Read the guide and examples."
    )


@pytest.mark.parametrize(
    "box",
    [
        (5, 20, 100, 60),
        (0, 100, 100, 102),
        (0, 19, 320, 21),
        (0, 10, 7, 11),
        (0, 13, 10, 16),
    ],
)
def test_unrelated_images_are_preserved(box):
    pictures = [{"bbox": box}]
    link = {"bbox": (0, 0, 100, 20)}
    blocks = [{"lines": [link]}]
    assert RawPageFitz._remove_link_strips(pictures, [link], blocks) == pictures


def test_image_only_link_keeps_its_image():
    pictures = [{"bbox": (0, 19, 80, 21)}]
    links = [{"bbox": (0, 0, 80, 20)}]
    assert RawPageFitz._remove_link_strips(pictures, links, []) == pictures


def test_default_hyperlink_and_missing_shape_destination():
    assert Hyperlink().destination == {"uri": ""}
    span = TextSpan({"text": "Read the guide"})
    for shape in (Fill, Hyperlink):
        link = shape({"type": RectType.HYPERLINK.value})
        assert not span._parse_text_format(link)
    assert not span.style


@pytest.mark.parametrize("data", [{}, {"uri": ""}, {"uri": "  "}, {"uri": None}, {"uri": 8},
                                  {"uri": "https://example.org/\x00broken"}])
def test_restored_incomplete_link_preserves_text_without_a_relationship(data):
    doc = Document()
    style = {"type": RectType.HYPERLINK.value, **data}
    span = TextSpan({"text": "Read the guide", "style": [style]})
    span.make_docx(doc.add_paragraph())
    output = BytesIO()
    doc.save(output)
    result = Document(output)
    assert result.paragraphs[0].text == "Read the guide"
    assert not list(result.element.body.iter(qn("w:hyperlink")))
    assert not any(rel.is_external for rel in result.part.rels.values())
