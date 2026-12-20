"""Attach artwork to a heading before changing the number of columns."""

from docx import Document
from docx.enum.section import WD_SECTION
import pymupdf as fitz
import pytest

from pdf2docx import Converter


def columns(header):
    with fitz.open() as pdf:
        for i in range(4):
            page = pdf.new_page(width=450, height=560)
            for j in range(3):
                bg = fitz.Pixmap(fitz.csRGB, (0, 0, 24, 24), False)
                bg.clear_with(240 - 6 * j)
                page.insert_image((j * 105, 0, j * 105 + 105, 100),
                                  pixmap=bg, keep_proportion=False)
            title = f"Chapter {i}   " + "Field notes for two newspaper columns across the entire page"
            page.insert_text((45, 87), title, fontsize=11)
            for j in range(8):
                for x, k in [(45, "Left"), (245, "Right")]:
                    page.insert_text((x, 120 + 18 * j), f"{k} article {i} block number {j}", fontsize=10)
            page.insert_text((400, 31 if header else 537), str(10+i), fontsize=10)
        return pdf.tobytes()


@pytest.mark.parametrize("header", [False, True])
@pytest.mark.parametrize("mode", ["direct", "batch", "layout", "workers"])
def test_title_anchors_keep_page_number_and_positions(header, mode, tmp_path):
    target = tmp_path / "news.docx"
    data = columns(header)
    with Converter(stream=data) as cv:
        if mode == "layout":
            cv.parse(headers_footers="word")
            with Converter(stream=data) as other:
                other.restore(cv.store())
                other.make_docx(target)
        elif mode == "batch":
            cv.convert_batched(target, headers_footers="word", batch_size=1)
        else:
            cv.convert(target, headers_footers="word", multi_processing=mode == "workers", cpu_count=2)

    doc = Document(target)
    assert len(doc.sections) == 8
    titles = [p for p in doc.paragraphs if p.text.startswith("Chapter ")]
    assert len(titles) == 4
    assert len(doc.element.body.xpath(".//wp:anchor")) == 12
    for i, p in enumerate(titles):
        assert p.text.startswith(f"Chapter {i} ")
        assert p._p.xpath(".//wp:positionH/@relativeFrom") == ["page"] * 3
        assert [int(v) / 12700 for v in p._p.xpath(".//wp:positionH/wp:posOffset/text()")] == [0, 105, 210]
        assert p._p.xpath(".//wp:positionV/wp:posOffset/text()") == ["0"] * 3
        initial, body = doc.sections[2 * i:2 * i + 2]
        assert initial.start_type == WD_SECTION.NEW_PAGE
        assert body.start_type == WD_SECTION.CONTINUOUS
        for section in (initial, body):
            area = section.header if header else section.footer
            assert area.paragraphs[0].text == str(10 + i)


def test_default_mode_retains_original_spacer_anchor(tmp_path):
    target = tmp_path / "news.docx"
    with Converter(stream=columns(False)) as cv:
        cv.convert(target)
    doc = Document(target)
    assert len(doc.paragraphs[0]._p.xpath(".//wp:anchor")) == 3
    assert not doc.paragraphs[1]._p.xpath(".//wp:anchor")
