"""Multiple columns belong to one Word section, including across page boundaries."""

from docx import Document
from docx.enum.section import WD_SECTION
from docx.oxml.ns import qn
import pymupdf as fitz
import pytest

from pdf2docx import Converter


def newspaper(heading, rows=8):
    with fitz.open() as pdf:
        for i in range(2):
            page = pdf.new_page(width=450, height=560)
            if heading:
                page.insert_text(
                    (45, 50),
                    "A title stretching all the way across the page to both sides of the columns",
                    fontsize=11,
                )
            for j in range(rows):
                for x, k in [(45, "Left"), (245, "Right")]:
                    page.insert_text(
                        (x, 92 + 15 * j),
                        f"{k} article {i} block number {j}",
                        fontsize=10,
                    )
        return pdf.tobytes()


@pytest.mark.parametrize("heading", [True, False])
@pytest.mark.parametrize("mode", ["default", "restored", "batch", "workers"])
def test_column_breaks_do_not_introduce_page_sections(tmp_path, heading, mode):
    path = tmp_path / "newspaper.pdf"
    path.write_bytes(newspaper(heading))
    target = path.with_suffix(".docx")
    with Converter(path) as converter:
        if mode == "restored":
            converter.parse()
            with Converter(path) as other:
                other.restore(converter.store())
                other.make_docx(target)
        elif mode == "batch":
            converter.convert_batched(target, batch_size=1)
        else:
            converter.convert(target, multi_processing=mode == "workers", cpu_count=2)
    doc = Document(target)
    assert sum(s.start_type == WD_SECTION.NEW_PAGE for s in doc.sections) == 2
    assert all(s.start_type != WD_SECTION.NEW_COLUMN for s in doc.sections)
    body = doc.element.body
    assert len(body.xpath('.//w:br[@w:type="column"]')) == 2
    assert len(body.xpath('.//w:cols[@w:num="2"]')) == 2
    assert all(
        p.paragraph_format.line_spacing.pt <= 1
        for p in doc.paragraphs
        if p._p.xpath("w:pPr/w:sectPr")
    )
    text = "".join(e.text or "" for e in body.iter(qn("w:t")))
    labels = [
        f"{side} article {i} block number {j}"
        for i in range(2)
        for side in ("Left", "Right")
        for j in range(8)
    ]
    assert all(text.count(label) == 1 for label in labels)
    assert [text.index(label) for label in labels] == sorted(
        text.index(label) for label in labels
    )
