"""A figure with multiple panels can share a row with a column of body text."""

from io import BytesIO
import json

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter


def article(figure_on_left=True, *, pictures=3, rows=6, numbers=False):
    with fitz.open() as pdf:
        page = pdf.new_page(width=520, height=360)
        image_left, prose_left = (36, 274) if figure_on_left else (274, 36)
        for i in range(3):
            x = image_left + 74 * i
            rect = fitz.Rect(x, 38, x + 56, 150)
            if i < pictures:
                pixmap = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 60, 120), False)
                pixmap.clear_with(55 + i * 40)
                page.insert_image(rect, stream=pixmap.tobytes("png"))
            else:
                page.draw_rect(rect, width=0.8)
        page.insert_text((prose_left, 53), "Methods", fontsize=12)
        for i in range(rows):
            text = f"The procedure uses numbered samples {i}."
            if numbers:
                text = "123456789 " * 3 + f"12345{i}"
            page.insert_text((prose_left, 72 + i * 14), text, fontsize=10)
        for i in range(7):
            for x, label in ((36, "Left"), (274, "Right")):
                page.insert_text((x, 174 + i * 14), f"{label} column with more observations, line {i}.", fontsize=10)
        pdf.set_toc([[1, "Methods", 1]])
        return pdf.tobytes()


@pytest.mark.parametrize("on_left", [True, False])
@pytest.mark.parametrize("restore", [False, True])
def test_figure_is_confined_to_its_own_column(on_left, restore):
    data = article(on_left)
    out = BytesIO()
    with Converter(stream=data) as converter:
        converter.parse(heading_styles="outline")
        assert [s.num_cols for s in converter.pages[0].sections] == [2]
        if restore:
            converter.restore(json.loads(json.dumps(converter.store())))
        converter.make_docx(out)
    document = Document(out)
    body = document.element.body
    assert len(body.xpath(".//w:drawing")) == 3
    assert [p.text for p in document.paragraphs if p.style.name == "Heading 1"] == ["Methods"]
    text = "".join(body.xpath(".//w:t/text()"))
    assert text.count("numbered samples") == 6
    assert text.index("Left column") < text.index("Right column")
    assert (text.index("Left column") < text.index("Methods")) == on_left


@pytest.mark.parametrize("settings", [
    {"pictures": 0}, {"pictures": 1}, {"rows": 2}, {"numbers": True},
])
def test_require_both_images_and_an_adjacent_prose_column(settings):
    with Converter(stream=article(**settings)) as converter:
        converter.parse()
        assert converter.pages[0].sections[0].num_cols == 1
