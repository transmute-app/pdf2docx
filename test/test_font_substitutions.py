"""Caller-specified font families keep styling and survive all conversion paths."""

from io import BytesIO
import json
import subprocess
import sys
from types import MappingProxyType

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter


@pytest.fixture
def report(tmp_path):
    path = tmp_path / "report.pdf"
    with fitz.open() as pdf:
        for i in range(2):
            page = pdf.new_page(width=330, height=240)
            page.insert_text((45, 60), f"Title {i}", fontname="hebo", fontsize=18)
            page.insert_text((45, 120), "Paragraph", fontname="helv", fontsize=12)
            page.insert_text((45, 175), "Code", fontname="cour", fontsize=10)
        pdf.save(path)
    return path


def _names(doc):
    return doc.element.body.xpath(".//w:rFonts/@w:ascii")


@pytest.mark.parametrize("mode", ["normal", "restored", "batch", "workers", "cli"])
def test_font_substitutions_resolve_faces_before_families(report, mode):
    target = report.with_suffix(".docx")
    names = {" helvetica ": "Times New Roman", "Helvetica-BOLD": "源ノ角ゴシック"}
    options = {"font_substitutions": MappingProxyType(names)}
    with Converter(report) as cv:
        if mode == "restored":
            cv.parse(**options)
            layout = json.loads(json.dumps(cv.store()))
            with Converter(report) as other:
                other.restore(layout)
                other.make_docx(target)
        elif mode == "batch":
            cv.convert_batched(target, batch_size=1, **options)
        elif mode == "cli":
            result = subprocess.run(
                [sys.executable, "-c", "from pdf2docx.main import main; main()", "convert", report,
                 "--font_substitutions=" + json.dumps(names, ensure_ascii=False)],
                capture_output=True, text=True, timeout=45,
            )
            assert result.returncode == 0, result.stderr
        else:
            cv.convert(target, multi_processing=mode == "workers", cpu_count=2, **options)
        previous = BytesIO()
        cv.convert(previous)

    doc = Document(target)
    normal = Document(previous)
    assert _names(doc) == ["源ノ角ゴシック", "Times New Roman", "Courier"] * 2
    assert _names(normal) == ["Helvetica", "Helvetica", "Courier"] * 2
    assert list(names) == [" helvetica ", "Helvetica-BOLD"]
    for xpath in [".//w:t/text()", ".//w:sz/@w:val", ".//w:pgMar/@w:left", ".//w:b/@w:val"]:
        assert doc.element.body.xpath(xpath) == normal.element.body.xpath(xpath)
    assert doc.element.body.xpath(".//w:rFonts/@w:eastAsia") == _names(doc)


def test_family_only_mapping_preserves_emphasis_without_recursing(report):
    out = BytesIO()
    with Converter(report) as cv:
        cv.convert(out, font_substitutions={"Helvetica": "Arial", "Arial": "Tahoma"})
    doc = Document(out)
    assert _names(doc) == ["Arial", "Arial", "Courier"] * 2
    title, = [p for p in doc.paragraphs if p.text == "Title 0"]
    assert title.runs[0].bold


@pytest.mark.parametrize("mapping", [
    None, "Arial", [("Arial", "Aptos")], {0: "A"}, {"A": None}, {"": "B"},
    {"Arial": "\t"}, {"A": "word\x00font"}, {"Arial": "A", "ARIAL": "B"},
])
def test_invalid_font_map_does_not_replace_destination(report, mapping):
    target = report.with_suffix(".docx")
    target.write_bytes(b"previous document")
    with Converter(report) as cv:
        with pytest.raises((ValueError, TypeError), match="font_substitutions"):
            cv.convert(target, font_substitutions=mapping)
        assert not cv.pages
    assert target.read_bytes() == b"previous document"
