"""Printed contents dots can be text, a dashed rule or separate rectangles."""

from io import BytesIO

from docx import Document
from docx.oxml.ns import qn
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.page.contents import _dotted_path


def contents(decoration="text", linked=True):
    with fitz.open() as doc:
        for _ in range(3):
            doc.new_page(width=460, height=400)
        page = doc[0]
        page.insert_text((207, 38), "Catalog", fontsize=13)
        for target, label in enumerate(("Chapter one", "Chapter two"), 1):
            y = 48 + 26 * target
            number = str(target + 1)
            point = (32, y)
            end = 425
            if decoration == "inline":
                page.insert_text(point, label + "." * 96 + number, fontsize=12)
            else:
                page.insert_text(point, label, fontsize=12)
                start = 32 + fitz.get_text_length(label, fontsize=12)
                if decoration == "text":
                    page.insert_text((start+3, y), "." * int((end - start - 5) // 2.78), fontsize=10)
                if decoration == "dashes":
                    page.draw_line((start+2, y-1), (end-2, y-1), dashes="[1 3] 0", width=0.8)
                if decoration == "dots":
                    shape = page.new_shape()
                    for x in range(int(start+3), end-2, 4):
                        shape.draw_rect((x, y-1, x+0.7, y-0.3))
                    shape.finish(fill=(0, 0, 0), color=None, width=0)
                    shape.commit()
                page.insert_text((end, y), number, fontsize=12)
            if linked:
                page.insert_link({"kind": fitz.LINK_GOTO, "from": fitz.Rect(30, y-12, 436, y+3),
                                  "page": target, "to": fitz.Point(0, 0)})
            doc[target].insert_text((32, 38), label)
        return doc.tobytes()


@pytest.mark.parametrize("kind", ["text", "inline", "dashes", "dots"])
@pytest.mark.parametrize("mode", ["full", "saved", "partial", "batch"])
def test_contents_leaders_are_editable(tmp_path, kind, mode):
    output = tmp_path / "chapters.docx"
    with Converter(stream=contents(kind)) as pdf:
        if mode == "saved":
            pdf.parse()
            pdf.serialize(tmp_path / "contents.json")
            pdf.deserialize(tmp_path / "contents.json")
            pdf.make_docx(output)
        elif mode == "batch":
            pdf.convert_batched(output, batch_size=1)
        else:
            pdf.convert(output, end=1 if mode == "partial" else None)

    doc = Document(output)
    assert not doc.tables
    assert not doc.element.body.xpath(".//w:drawing")
    paragraphs = doc.element.body.xpath(".//w:p[w:pPr/w:tabs/w:tab[@w:leader='dot']]")
    assert len(paragraphs) == 2
    for i, row in enumerate(paragraphs):
        assert row.xpath("./w:pPr/w:tabs/w:tab/@w:val") == ["right"]
        assert len(row.xpath(".//w:r/w:tab")) == 1
        title = ("Chapter one", "Chapter two")[i]
        assert row.xpath(".//w:t/text()") == [title, str(i+2)]
        targets = row.xpath("./w:hyperlink/@w:anchor")
        assert targets == ([] if mode == "partial" else [f"PdfPage{i+2}"] * 2)


@pytest.mark.parametrize("kind, linked", [("text", False), ("none", True)])
def test_no_leaders_for_ordinary_text_or_undecorated_links(kind, linked):
    output = BytesIO()
    with Converter(stream=contents(kind, linked)) as pdf:
        pdf.convert(output)
    body = Document(output).element.body
    assert not body.xpath(".//w:tab[@w:leader]")
    if linked:
        assert body.xpath(".//w:hyperlink")
    else:
        assert "........" in "".join(node.text for node in body.iter(qn("w:t")))


@pytest.mark.parametrize("pattern", [None, "", "[] 0", "[2] 0", "[bad 1] 0",
                                     "[1 0] 0", "[13 3] 0", "[2 15] 0"])
def test_other_strokes_cannot_become_dots(pattern):
    path = {"type": "s", "items": [("l",)], "rect": (10, 100, 150, 100), "dashes": pattern}
    assert not _dotted_path(path, 10, 150, 100)
