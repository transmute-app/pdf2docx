"""Repeated top and bottom labels belong to the source page, even with batches."""

from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.page import running


def report(*, n=4, omit=(), offset=0, decoration=False, gap=False, number_only=False):
    with fitz.open() as pdf:
        for i in range(n):
            page = pdf.new_page(width=400, height=510)
            if i not in omit:
                page.insert_text((36, 31), "Field report", fontsize=11, fontname="hebo")
                if decoration:
                    page.draw_rect((32, 14, 205, 37))
                text = str(i + 1 + offset)
                if not number_only:
                    text = f"Page {text} of {n + offset}"
                x = 364 - fitz.get_text_length(text, fontsize=10)
                page.insert_text((x, 486), text, fontsize=10)
            page.insert_text((46, 47 if gap else 84), f"Chapter {i + 1}", fontsize=15)
            page.insert_text((46, 130), f"Sample body paragraph {i + 1}", fontsize=12)
        return pdf.tobytes()


def body_text(doc):
    return " ".join(doc.element.body.xpath(".//w:t/text()"))


@pytest.mark.parametrize("mode", ["direct", "layout", "batch", "worker"])
def test_native_headers_and_literal_footers(mode, tmp_path):
    source = tmp_path / "paper.pdf"
    source.write_bytes(report(n=5, omit=(2,), offset=8))
    target = tmp_path / "out.docx"
    with Converter(source) as pdf:
        if mode == "layout":
            pdf.parse(headers_footers="word")
            assert pdf.pages[0].header == "Field report"
            assert pdf.pages[1].footer == "Page 10 of 13"
            saved = json.loads(json.dumps(pdf.store()))
            with Converter(source) as other:
                other.restore(saved)
                other.make_docx(target)
        elif mode == "batch":
            pdf.convert_batched(target, headers_footers="word", batch_size=1)
        else:
            pdf.convert(target, headers_footers="word", multi_processing=mode == "worker", cpu_count=3)
            for page in pdf.pages:
                assert all(line.parent is None for row in page.running.values() for line in row)
                assert not any(span.chars for row in page.running.values()
                               for line in row for span in line.spans)
    doc = Document(target)
    assert len(doc.sections) == 5
    assert body_text(doc).count("Chapter") == 5
    assert "Field report" not in body_text(doc)
    assert "Page " not in body_text(doc)
    for i, section in enumerate(doc.sections):
        head = section.header.paragraphs[0]
        expected = "" if i == 2 else "Field report"
        assert head.text == expected
        if expected:
            assert head.runs[0].bold
        number = "" if i == 2 else f"Page {9 + i} of 13"
        assert section.footer.paragraphs[0].text == number
    with ZipFile(target) as parts:
        # Consecutive identical headers inherit a single definition.
        assert len([n for n in parts.namelist() if n.startswith("word/header")]) == 3


def test_remove_or_preserve_body_text_and_default_has_no_scan(monkeypatch):
    def fail(*args):
        raise AssertionError("extra scan for a normal export")

    with Converter(stream=report()) as pdf:
        clean, default = BytesIO(), BytesIO()
        pdf.convert(clean, headers_footers="remove")
        assert "Field report" not in str(pdf.store())
        monkeypatch.setattr(running, "_candidates", fail)
        pdf.convert(default)
        assert all("running" not in page for page in pdf.store()["pages"])
    doc = Document(clean)
    assert body_text(doc).count("Sample body") == 4
    assert "Field report" not in body_text(doc)
    assert "Page " not in body_text(doc)
    assert "headerReference" not in doc.element.body.xml
    assert body_text(Document(default)).count("Field report") == 4


def test_partial_selection_preserves_original_numbers():
    with Converter(stream=report(n=10, number_only=True)) as pdf:
        out = BytesIO()
        pdf.convert(out, pages=[1, 5, 9], headers_footers="word")
        assert [s.footer.paragraphs[0].text for s in Document(out).sections] == ["2", "6", "10"]
        single = BytesIO()
        pdf.convert(single, pages=[1], headers_footers="remove")
        assert "Field report" in body_text(Document(single))


@pytest.mark.parametrize("options", [{"decoration": True}, {"gap": True}, {"omit": (1, 2)}])
def test_leave_unreliable_matches_in_body(options):
    out = BytesIO()
    with Converter(stream=report(**options)) as pdf:
        pdf.convert(out, headers_footers="word")
    assert body_text(Document(out)).count("Field report") == 4 - len(options.get("omit", ()))


@pytest.mark.parametrize("mode", [True, 1, "yes", None, []])
def test_invalid_setting_is_rejected_before_parsing(mode):
    with Converter(stream=report()) as pdf, pytest.raises(ValueError, match="headers_footers"):
        pdf.convert(BytesIO(), headers_footers=mode)


def test_alternating_titles_page_numbers_and_separator():
    with fitz.open() as pdf:
        for i in range(6):
            page = pdf.new_page(width=480, height=610)
            page.insert_text((35, 32), "Authors" if i % 2 else "Paper title", fontsize=11)
            page.insert_text((425, 32), str(i + 1), fontsize=11)
            page.draw_line((35, 38), (445, 38), width=0.75, color=(1, 0, 0))
            page.insert_text((36, 90), f"Body {i}", fontsize=12)
            page.insert_text((60, 187), f"Notes {i}")
        source = pdf.tobytes()
    out = BytesIO()
    with Converter(stream=source) as pdf:
        pdf.parse(headers_footers="word")
        pdf.restore(json.loads(json.dumps(pdf.store())))
        pdf.make_docx(out)
    doc = Document(out)
    for i, section in enumerate(doc.sections):
        head = section.header.paragraphs[0]
        assert head.text == ("Authors" if i % 2 else "Paper title") + f"\t{i + 1}"
        assert head._p.xpath(".//w:pBdr/w:bottom/@w:color") == ["FF0000"]
        assert head._p.xpath(".//w:pBdr/w:bottom/@w:sz") == ["6"]
        assert head._p.xpath(".//w:tabs/w:tab/@w:val") == ["right"]
    assert body_text(doc).count("Body") == 6


def test_no_removal_on_repeated_table_headings_or_pages_without_body():
    with fitz.open() as pdf:
        for i in range(3):
            page = pdf.new_page(width=420, height=510)
            page.insert_text((35, 38), "Product")
            page.insert_text((264, 38), "Cost")
            for y in (20, 51, 90):
                page.draw_line((25, y), (400, y))
            for x in (25, 247, 400):
                page.draw_line((x, 20), (x, 90))
            page.insert_text((35, 76), f"Item {i}")
            page.insert_text((264, 76), str(i))
        source = pdf.tobytes()
    with Converter(stream=source) as pdf:
        tables = pdf.extract_tables(headers_footers="remove")
    assert [t[0] for t in tables] == [["Product", "Cost"]] * 3
    with fitz.open() as pdf:
        for _ in range(2):
            page = pdf.new_page()
            page.insert_text((55, 35), "Repeated title")
            page.insert_text((55, 805), "Repeated note")
        source = pdf.tobytes()
    with Converter(stream=source) as pdf:
        out = BytesIO()
        pdf.convert(out, headers_footers="remove")
    assert body_text(Document(out)).count("Repeated title") == 2


@pytest.mark.parametrize("damaged", [
    {"running": {"header": []}}, {"running": {"wrong": []}},
    {"running_rules": {"other": {}}}, {"running_rules": {"header": {"above": True}}},
])
def test_invalid_saved_labels_do_not_replace_pages(damaged):
    with Converter(stream=report()) as pdf:
        pdf.parse(headers_footers="word")
        layout = pdf.store()
        layout["pages"][0].update(damaged)
        with pytest.raises(ValueError, match="running text"):
            pdf.restore(layout)
        assert pdf.pages[0].header == "Field report"


def test_different_column_positions_and_colored_strip_keep_text_in_body():
    with fitz.open() as pdf:
        for i in range(3):
            page = pdf.new_page(width=400, height=510)
            page.insert_text((45 + 25 * i, 30), "Repositioned text")
            page.insert_text((35, 95), "Body")
            page.insert_text((35, 488), "Footer")
            pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 310, 2), False)
            pix.clear_with(250)
            pix.set_rect(pix.irect, (225, 24, 45))
            page.insert_image((33, 474, 343, 476), stream=pix.tobytes("png"))
        data = pdf.tobytes()
    with Converter(stream=data) as pdf:
        out = BytesIO()
        pdf.convert(out, headers_footers="remove")
    text = body_text(Document(out))
    assert text.count("Repositioned text") == text.count("Footer") == 3


def test_figure_overlay_and_rasterized_rule():
    # The first figure has dozens of text overlays attached to a wide image.
    # The following two headers are adjacent to narrow monochrome strips.
    path = Path(__file__).parent / "samples" / "demo-whisper_2_3.pdf"
    with Converter(path) as pdf:
        pdf.parse(pages=[3, 5, 6], headers_footers="word")
        assert not pdf.pages[3].running
        for i in (5, 6):
            assert pdf.pages[i].header.endswith(f"\t{i + 1}")
            assert pdf.pages[i].running_rules["header"]["width"] == pytest.approx(1, abs=0.2)


def test_no_ocr_or_position_assumption_on_rotated_pages():
    with fitz.open(stream=report()) as pdf:
        for page in pdf:
            page.set_rotation(90)
        source = pdf.tobytes()
    with Converter(stream=source) as pdf:
        pdf.parse(headers_footers="word")
        assert not any(page.running for page in pdf.pages)


def test_three_part_footer_and_rotating_document_numbers():
    with fitz.open() as pdf:
        for i in range(4):
            page = pdf.new_page(width=400, height=510)
            page.insert_text((30, 75), "First body line")
            page.insert_text((30, 177), f"Line {i}")
            page.insert_text((30, 488), "Fieldwork")
            page.insert_text((174, 488), "Series A")
            page.insert_text((329, 488), f"{i+1} / 4")
        data = pdf.tobytes()
    with Converter(stream=data) as pdf:
        out = BytesIO()
        pdf.convert(out, headers_footers="word")
    doc = Document(out)
    for i, section in enumerate(doc.sections):
        p = section.footer.paragraphs[0]
        assert p.text == f"Fieldwork\tSeries A\t{i+1} / 4"
        assert p._p.xpath(".//w:tabs/w:tab/@w:val") == ["left", "right"]


@pytest.mark.parametrize("mode", ["word", "remove"])
def test_join_only_removes_page_boundaries_without_native_margin_content(mode):
    with fitz.open() as pdf:
        for i, top in enumerate((320, 60)):
            page = pdf.new_page(width=360, height=500)
            page.insert_text((32, 29), "Station report")
            page.insert_text((32, 478), f"Page {i + 1} of 2")
            for x in (32, 212, 328):
                page.draw_line((x, top), (x, top + 120))
            for y in (top, top + 60, top + 120):
                page.draw_line((32, y), (328, y))
            page.insert_text((42, top + 25), "Station", fontname="hebo")
            page.insert_text((222, top + 25), "Output", fontname="hebo")
            page.insert_text((42, top + 85), "North" if not i else "South")
            page.insert_text((222, top + 85), str(45 + i))
        data = pdf.tobytes()
    target = BytesIO()
    with Converter(stream=data) as pdf:
        pdf.convert(target, join_tables=True, headers_footers=mode)
        tables = pdf.extract_tables(join_tables=True, headers_footers=mode)
    assert tables == [[["Station", "Output"], ["North", "45"], ["South", "46"]]]
    document = Document(target)
    if mode == "word":
        assert len(document.tables) == len(document.sections) == 2
        assert document.sections[1].footer.paragraphs[0].text == "Page 2 of 2"
    else:
        assert len(document.tables) == len(document.sections) == 1
        assert len(document.tables[0].rows) == 3
