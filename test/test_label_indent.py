"""A colon can end a label before a paragraph with a two-character indent."""

from io import BytesIO

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.text.Line import Line
from pdf2docx.text.Lines import Lines


@pytest.mark.parametrize("colon", ["：", ":"])
def test_indented_body_after_a_salutation(colon):
    label = "各位同事" + colon
    body = ["下周开始每天早上九点开放图书馆。", "如有任何问题请及时联系我们的同事。", "谢谢大家。"]
    with fitz.open() as pdf:
        page = pdf.new_page(width=360, height=300)
        for i, text in enumerate([label, *body]):
            page.insert_text((68 if i == 1 else 40, 48 + 24 * i), text, fontname="china-s", fontsize=14)
        data = pdf.tobytes()
    output = BytesIO()
    with Converter(stream=data) as cv:
        cv.convert(output)
    first, second = [p for p in Document(output).paragraphs if p.text]
    assert first.text.strip() == label
    assert "".join(second.text.split()) == "".join(body)
    assert second.paragraph_format.first_line_indent.pt == pytest.approx(28)


@pytest.mark.parametrize("label,indent,continuation,edge,expected", [
    ("For review:", 20, 0, 180, 2),
    ("For review:  ", 20, 0, 180, 2),
    ("For review", 20, 0, 180, 1),
    ("For review:", 4, 0, 180, 1),
    ("For review:", 40, 20, 180, 1),
    ("For review:", 20, 0, 52, 1),
    ("For review:", 20, 20, 180, 1),
])
def test_label_needs_a_real_first_line_indent(label, indent, continuation, edge, expected):
    rows = [(label, 0, 65), ("Body", indent, edge), ("Continued", continuation, 180)]
    lines = Lines([
        Line({"spans": [{"bbox": (x, 20 * i, right, 20 * i + 12), "text": text, "size": 10}]})
        for i, (text, x, right) in enumerate(rows)
    ])
    assert len(lines.split_vertically_by_text(0.1, 0.85)) == expected
    assert len(lines.split_vertically_by_text(0.1, 5)) == 1
    assert len(Lines(list(lines)[:2]).split_vertically_by_text(0.1, 0.85)) == 1


def test_empty_text_has_no_paragraphs():
    assert Lines().split_vertically_by_text(0.1, 0.85) == []
