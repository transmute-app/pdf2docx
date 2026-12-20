"""Match actual PDF outlines to Word heading styles without adding text."""

from io import BytesIO

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.main import PDF2DOCX
from pdf2docx.text.TextBlock import TextBlock


def report():
    with fitz.open() as pdf:
        page = pdf.new_page()
        page.insert_text((40, 44), "Introduction", fontsize=16)
        page.insert_text((40, 74), "1.1 Results", fontsize=14)
        page.insert_text((40, 99), "A separate paragraph.", fontsize=14)
        page.insert_text((40, 124), "Results are discussed below.", fontsize=14)
        # A PDF can store wrapped lines in reverse order.
        page.insert_text((40, 193), "over time", fontsize=14)
        page.insert_text((40, 175), "Measured changes", fontsize=14)
        page = pdf.new_page()
        page.insert_text((40, 45), "Results", fontsize=18)
        page.insert_text((40, 100), "2. Summary", fontsize=17)
        page.insert_text((40, 145), "Details", fontsize=11)
        page.insert_text((40, 220), "Details", fontsize=16)
        pdf.set_toc([
            [1, "INTRODUCTION", 1], [2, "1.1 Results", 1], [2, "Absent title", 1],
            [2, "Measured changes over time", 1], [1, "Summary", 2], [2, "Details", 2],
        ])
        return pdf.tobytes()


def headings(document):
    return [(p.style.name, " ".join(p.text.split())) for p in document.paragraphs
            if p.style.name.startswith("Heading")]


@pytest.mark.parametrize("mode", ["regular", "saved", "staged", "workers", "batch", "cli"])
def test_outline_headings_are_editable_and_page_local(tmp_path, mode):
    output = tmp_path / "structured.docx"
    if mode == "cli":
        source = tmp_path / "outline.pdf"
        source.write_bytes(report())
        PDF2DOCX.convert(source, output, heading_styles="outline")
    else:
        with Converter(stream=report()) as pdf:
            if mode == "batch":
                pdf.convert_batched(output, batch_size=1, heading_styles="outline")
            elif mode in ("saved", "staged"):
                pdf.load_pages().parse_document(heading_styles="outline").parse_pages()
                if mode == "saved":
                    pdf.serialize(tmp_path / "data.json")
                    pdf.deserialize(tmp_path / "data.json")
                pdf.make_docx(output)
            else:
                pdf.convert(output, heading_styles="outline", multi_processing=mode == "workers",
                            cpu_count=2)
    doc = Document(output)
    assert headings(doc) == [
        ("Heading 1", "Introduction"), ("Heading 2", "1.1 Results"),
        ("Heading 2", "Measured changes over time"), ("Heading 1", "2. Summary"),
        ("Heading 2", "Details"),
    ]
    title = next(p for p in doc.paragraphs if p.text == "Introduction")
    assert title.runs[0].font.size.pt == 16
    assert title.paragraph_format.keep_with_next is False
    assert title.paragraph_format.keep_together is False
    assert [p.style.name for p in doc.paragraphs if p.text == "Details"] == ["Normal", "Heading 2"]
    assert not any("Absent title" in p.text for p in doc.paragraphs)


def test_outline_is_opt_in_and_respects_selection():
    output, plain = BytesIO(), BytesIO()
    with Converter(stream=report()) as pdf:
        pdf.convert(output, heading_styles="outline", pages=[1])
        pdf.convert(plain)
    assert headings(Document(output)) == [("Heading 1", "2. Summary"), ("Heading 2", "Details")]
    assert not headings(Document(plain))


@pytest.mark.parametrize("mode", ["all", True, None, 1])
def test_invalid_mode_before_output(mode):
    with Converter(stream=report()) as pdf, pytest.raises(ValueError, match="heading_styles"):
        pdf.convert(BytesIO(), heading_styles=mode)
    assert not pdf.pages


@pytest.mark.parametrize("level", [True, -1, 10, "1"])
def test_saved_heading_levels_are_validated(level):
    with pytest.raises(ValueError, match="heading level"):
        TextBlock({"heading_level": level})


def test_single_outline_scan_across_batches(monkeypatch, tmp_path):
    pdf_bytes = report()
    with Converter(stream=pdf_bytes) as pdf:
        get_toc = pdf.fitz_doc.get_toc
        calls = []

        def read_outline():
            calls.append(1)
            return get_toc()

        monkeypatch.setattr(pdf.fitz_doc, "get_toc", read_outline)
        pdf.convert_batched(tmp_path / "a.docx", batch_size=1)
        assert not calls
        pdf.convert_batched(tmp_path / "b.docx", batch_size=1, heading_styles="outline")
        assert len(calls) == 1


def test_deep_and_external_destinations():
    from types import SimpleNamespace
    from pdf2docx.page.outline import outline_by_page

    pdf = SimpleNamespace(get_toc=lambda: [
        [1, "External", -1], [2, " ", 1], [10, "Nested heading", 4],
    ])
    assert outline_by_page(pdf, "outline") == {3: [(9, "Nested heading")]}


def test_table_cells_are_not_headings():
    with fitz.open() as pdf:
        page = pdf.new_page()
        for x in [30, 140, 280]:
            page.draw_line((x, 30), (x, 110))
        for y in [30, 70, 110]:
            page.draw_line((30, y), (280, y))
        page.insert_text((40, 55), "Category")
        page.insert_text((40, 95), "Development")
        pdf.set_toc([[1, "Category", 1]])
        raw = pdf.tobytes()
    output = BytesIO()
    with Converter(stream=raw) as converter:
        converter.convert(output, heading_styles="outline")
    doc = Document(output)
    assert doc.tables
    assert not doc.element.body.xpath(".//w:pStyle[starts-with(@w:val,'Heading')]")
