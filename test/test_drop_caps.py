"""Native dropped initials must not reorder all the text alongside them."""

from io import BytesIO
import json

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter


def _story(letter="S", *, rows=3, gap=4, stagger=False, intro="pring", link=False):
    with fitz.open() as pdf:
        page = pdf.new_page(width=360, height=270)
        x = 40
        width = fitz.get_text_length(letter, fontsize=36)
        page.insert_text((x, 79), letter, fontsize=36, color=(0, .5, 0))
        if link:
            page.insert_link({"kind": fitz.LINK_URI, "uri": "https://example.com",
                              "from": fitz.Rect(x, 40, x + width, 89)})
        text = [intro + " arrives with longer mornings", "and birds return to the garden",
                "while the last of the frost melts"]
        # Deliberately paint the short lines out of order.
        for i in reversed(range(rows)):
            offset = 7 if i == 1 and stagger else 0
            page.insert_text((x + width + gap + offset, 51 + 15 * i), text[i], fontsize=10)
        page.insert_text((x, 96), "away between the stones beside the pond.", fontsize=10)
        return pdf.tobytes()


@pytest.mark.parametrize("mode", ["regular", "restore", "batch"])
def test_wrapped_lines_keep_source_order_and_emphasis(tmp_path, mode):
    output = tmp_path / "story.docx"
    source = _story()
    with Converter(stream=source) as cv:
        if mode == "restore":
            cv.parse()
            layout = json.loads(json.dumps(cv.store()))
            block = cv.pages[0].sections[0][0].blocks[0]
            assert block.text.startswith("Spring")
            assert block.raw_text.startswith("Spring")
            with Converter(stream=source) as other:
                other.restore(layout)
                other.make_docx(output)
        elif mode == "batch":
            cv.convert_batched(output, batch_size=1)
        else:
            cv.convert(output)

    doc = Document(output)
    cap, = [p for p in doc.paragraphs if p._p.xpath("w:pPr/w:framePr")]
    assert cap.text == "S"
    tags = [element.tag.rsplit("}", 1)[-1] for element in cap._p.pPr]
    assert tags.index("framePr") < tags.index("widowControl")
    assert str(cap.runs[0].font.color.rgb) in {"007F00", "008000"}
    assert cap._p.xpath("w:pPr/w:framePr/@w:dropCap") == ["drop"]
    assert cap._p.xpath("w:pPr/w:framePr/@w:lines") == ["3"]
    assert int(cap._p.xpath("w:pPr/w:framePr/@w:hSpace")[0]) == pytest.approx(80, abs=2)
    text = "".join(doc.element.body.xpath(".//w:t/text()"))
    assert "Spring arrives" in text
    assert text.index("longer") < text.index("birds") < text.index("frost") < text.index("stones")
    assert text.count("Spring") == 1
    assert not doc.element.body.xpath(".//w:tab | .//w:br")


@pytest.mark.parametrize("kwargs", [
    {"letter": "7"}, {"letter": "A."}, {"letter": "s"}, {"rows": 1},
    {"gap": 16}, {"stagger": True}, {"intro": "Title"}, {"link": True},
])
def test_large_marks_and_labels_are_not_drop_caps(kwargs):
    out = BytesIO()
    with Converter(stream=_story(**kwargs)) as pdf:
        pdf.convert(out)
    body = Document(out).element.body
    assert not body.xpath(".//w:framePr")
    text = "".join(body.xpath(".//w:t/text()"))
    assert kwargs.get("letter", "S") in text
    assert "mornings" in text
