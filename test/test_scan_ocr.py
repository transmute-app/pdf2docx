"""Local recognition of scans should never silently discard a blank or digital page."""

from io import BytesIO
import os
from pathlib import Path
from types import SimpleNamespace

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter, ConversionException
from pdf2docx.page import ocr


def image():
    with fitz.open() as source:
        page = source.new_page(width=420, height=260)
        page.insert_text((38, 54), "Monthly report", fontsize=23, fontname="hebo")
        page.insert_text((38, 105), "Total output 371 kWh", fontsize=18)
        page.insert_text((38, 159), "North station 2026", fontsize=18)
        return page.get_pixmap(matrix=fitz.Matrix(4, 4)).tobytes("png")


def scan(*, digital=False, mixed=False, hidden=False):
    with fitz.open() as pdf:
        page = pdf.new_page(width=420, height=260)
        page.insert_image(page.rect, stream=image())
        if digital:
            page.insert_text((38, 210), "Digital caption")
        if hidden:
            page.insert_text((38, 210), "Invisible transcript", render_mode=3)
        if mixed:
            pdf.new_page(width=420, height=260).insert_text((38, 90), "Second page")
        return pdf.tobytes()


def texts(doc):
    return [" ".join(p.text.split()) for p in doc.paragraphs if p.text.strip()]


@pytest.fixture
def language_data():
    try:
        folder = Path(fitz.get_tessdata())
        assert (folder / "eng.traineddata").is_file()
    except (OSError, RuntimeError, AssertionError):
        if os.environ.get("PDF2DOCX_TEST_OCR") == "1":
            pytest.fail("OCR integration needs English Tesseract language data")
        pytest.skip("English Tesseract language data unavailable")
    return folder


@pytest.mark.parametrize("mode", ["direct", "layout", "batch", "worker"])
def test_real_recognition_in_a_mixed_document(language_data, tmp_path, mode):
    path = tmp_path / "mixed.pdf"
    path.write_bytes(scan(hidden=True, mixed=True))
    out = tmp_path / "result.docx"
    options = dict(ocr=1, ocr_dpi=240, ocr_language="eng", tessdata=language_data)
    with Converter(path) as pdf:
        if mode == "layout":
            pdf.parse(**options)
            with Converter(path) as restored:
                restored.restore(pdf.store())
                restored.make_docx(out)
        elif mode == "batch":
            pdf.convert_batched(out, batch_size=1, **options)
        else:
            pdf.convert(out, multi_processing=mode == "worker", cpu_count=2, **options)
    doc = Document(out)
    assert texts(doc) == ["Monthly report", "Total output 371 kWh", "North station 2026", "Second page"]
    assert len(doc.sections) == 2
    assert not doc.element.body.xpath(".//w:drawing")
    assert "GlyphLessFont" not in doc.element.body.xml
    assert "Invisible" not in doc.element.body.xml


@pytest.mark.parametrize("rotation", [90, 180, 270])
def test_displayed_scan_is_not_clipped_by_rotation(language_data, rotation):
    width, height = (260, 420) if rotation % 180 else (420, 260)
    with fitz.open() as source:
        page = source.new_page(width=width, height=height)
        page.insert_image(page.rect, stream=image(), rotate=rotation)
        page.set_rotation(rotation)
        data = source.tobytes()
    out = BytesIO()
    with Converter(stream=data) as pdf:
        pdf.convert(out, ocr=1, tessdata=language_data)
    doc = Document(out)
    assert texts(doc) == ["Monthly report", "Total output 371 kWh", "North station 2026"]
    assert doc.sections[0].page_width.pt == 420
    assert doc.sections[0].page_height.pt == 260


@pytest.mark.parametrize("mode, caption", [(0, False), (1, True), (2, False)])
def test_modes_do_not_trigger_unwanted_recognition(monkeypatch, mode, caption):
    def unexpected(*args, **kwargs):
        pytest.fail("Unexpected language lookup")

    monkeypatch.setattr(fitz, "get_tessdata", unexpected)
    out = BytesIO()
    with Converter(stream=scan(digital=caption, hidden=True)) as pdf:
        pdf.convert(out, ocr=mode)
    doc = Document(out)
    assert texts(doc) == {0: [], 1: ["Digital caption"], 2: ["Invisible transcript"]}[mode]
    assert len(doc.element.body.xpath(".//w:drawing")) == int(mode != 2)


def test_pass_language_dpi_and_folder_and_preserve_unrecognized_scan(monkeypatch, tmp_path):
    for language in ("eng", "spa"):
        (tmp_path / f"{language}.traineddata").touch()
    calls = []

    def empty(pixmap, **settings):
        calls.append({"dpi": pixmap.xres, **settings})
        with fitz.open() as pdf:
            pdf.new_page(width=420, height=260)
            return pdf.tobytes()

    monkeypatch.setattr(fitz.Pixmap, "pdfocr_tobytes", empty)
    out = BytesIO()
    with Converter(stream=scan()) as pdf:
        pdf.convert(out, ocr=1, tessdata=tmp_path, ocr_dpi=180, ocr_language="eng+spa")
    assert calls == [{
        "language": "eng+spa", "dpi": 180,
        "tessdata": str(tmp_path),
    }]
    assert len(Document(out).element.body.xpath(".//w:drawing")) == 1


def test_no_engine_needed_for_a_blank_page():
    with fitz.open() as doc:
        doc.new_page()
        data = doc.tobytes()
    out = BytesIO()
    with Converter(stream=data) as pdf:
        pdf.convert(out, ocr=1, tessdata="missing")
    assert not texts(Document(out))


def test_missing_language_in_a_set_and_recovery(tmp_path):
    (tmp_path / "eng.traineddata").touch()
    dest = tmp_path / "previous.docx"
    dest.write_bytes(b"previous")
    options = dict(ocr=1, ocr_language="eng+spa", tessdata=tmp_path)
    with Converter(stream=scan(mixed=True)) as pdf:
        with pytest.raises(ConversionException, match="page 1.*spa.traineddata"):
            pdf.convert(dest, **options)
        assert dest.read_bytes() == b"previous"
        pdf.convert(dest, ignore_page_error=True, **options)
        assert pdf.skipped_pages == (0,)
    assert texts(Document(dest)) == ["Second page"]


def test_unavailable_engine_error_is_actionable(monkeypatch):
    def unavailable(*args):
        raise RuntimeError("no engine")

    monkeypatch.setattr(fitz, "get_tessdata", unavailable)
    with Converter(stream=scan()) as pdf:
        with pytest.raises(RuntimeError, match="TESSDATA_PREFIX"):
            pdf.convert(BytesIO(), ocr=1, raw_exceptions=True)


@pytest.mark.parametrize("name,value", [
    ("ocr_language", ""), ("ocr_language", 1), ("ocr_language", "eng+"),
    ("ocr_language", "../eng"), ("ocr_language", "eng;spa"), ("tessdata", ""),
    ("tessdata", 1), ("ocr_dpi", False), ("ocr_dpi", 0), ("ocr_dpi", 3.6), ("ocr_dpi", 1201),
])
def test_validate_ocr_settings_before_opening_an_output(name, value, tmp_path):
    target = tmp_path / "missing.docx"
    with Converter(stream=scan()) as pdf:
        with pytest.raises((TypeError, ValueError), match=name):
            pdf.convert(target, ocr=1, **{name: value})
        assert not pdf.pages
    assert not target.exists()


@pytest.mark.parametrize("rect", [(0, 0, 3600, 3600), (0, 0, 100, 15_000)])
def test_guard_page_raster_size_before_loading_language_models(rect):
    page = SimpleNamespace(rect=fitz.Rect(rect), get_image_info=lambda: [{}])
    with pytest.raises(ValueError, match="ocr_dpi"):
        ocr.recognize(page, {"ocr_dpi": 240})


def test_non_latin_and_vertical_line_sizes_follow_ink_bounds():
    line = {"dir": (1, 0), "bbox": (20, 30, 60, 45),
            "spans": [{"chars": [{"c": c} for c in "日本語の文"]}]}
    assert ocr._line_size(line) == 15
    line["dir"] = (0, 1)
    assert ocr._line_size(line) == 40
