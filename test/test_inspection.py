"""Source inspection works before conversion and preserves existing layouts."""

import json
import subprocess
import sys

import pymupdf as fitz
import pytest

from pdf2docx import ConversionCancelled, ConversionException, Converter
from pdf2docx.page.inspection import inspect_page


@pytest.fixture
def source():
    with fitz.open() as pdf:
        plain = pdf.new_page(width=300, height=400)
        plain.insert_text((20, 50), "Private text")
        plain.set_rotation(90)
        pixel = fitz.Pixmap(fitz.csRGB, (0, 0, 2, 2), False)
        pixel.clear_with(125)
        for caption in (False, True):
            page = pdf.new_page()
            page.insert_image((20, 20, 100, 100), pixmap=pixel)
            page.insert_text((20, 60), "Hidden words", render_mode=3)
            if caption:
                page.insert_text((20, 135), "Figure 1", fontname="cour")
        pdf.new_page().draw_rect((20, 20, 50, 70))
        pdf.new_page()
        return pdf.tobytes()


def test_inspection_counts(source):
    with Converter(stream=source) as cv:
        assert cv.page_count == 5
        report = cv.inspect()
        assert not cv.pages
    assert json.loads(json.dumps(report)) == report
    assert "Private" not in str(report) and "Hidden" not in str(report)
    assert report["page_count"] == 5
    pages = report["pages"]
    assert [p["kind"] for p in pages] == ["text", "image", "mixed", "other", "other"]
    assert pages[0] == {
        "page_index": 0, "width": 400, "height": 300, "rotation": 90, "kind": "text",
        "visible_characters": 11, "hidden_characters": 0, "replacement_characters": 0,
        "image_count": 0, "fonts": ["Helvetica"], "font_resources_without_files": ["Helvetica"],
    }
    assert pages[1]["visible_characters"] == 0
    assert pages[1]["hidden_characters"] == pages[2]["hidden_characters"] == 11
    assert pages[2]["visible_characters"] == 7
    assert pages[2]["fonts"] == ["Courier", "Helvetica"]
    assert pages[1]["image_count"] == pages[2]["image_count"] == 1
    assert not pages[-1]["fonts"]


def test_inspection_reuses_selection_without_replacing_layout(source):
    with Converter(stream=source) as cv:
        cv.parse(pages=2)
        layout = cv.store()
        assert cv.inspect(end=0) == {"page_count": 5, "pages": []}
        assert cv.inspect(3) == cv.inspect(pages=[-1, 3, 3])
        with pytest.raises(IndexError, match="out of range"):
            cv.inspect(pages=5)
        assert cv.inspect(pages=0)["page_count"] == 5
        assert cv.store() == layout


def test_inspection_needs_password(source):
    with fitz.open(stream=source) as pdf:
        data = pdf.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="owner")
    with Converter(stream=data) as cv:
        with pytest.raises(ConversionException, match="Require password"):
            cv.inspect()
    with Converter(stream=data, password="secret") as cv:
        assert cv.inspect(pages=0)["pages"][0]["visible_characters"] == 11


def test_inspection_limits_and_failure(source, monkeypatch):
    def fail(page):
        raise ValueError("broken input")

    with Converter(stream=source) as cv:
        with pytest.raises(ConversionCancelled):
            cv.inspect(should_cancel=iter([False, False, True]).__next__)
        with pytest.raises(ValueError, match="timeout"):
            cv.inspect(timeout=0)
        monkeypatch.setattr("pdf2docx.converter.inspect_page", fail)
        with pytest.raises(ConversionException, match="inspecting page 2") as caught:
            cv.inspect(pages=1)
        assert isinstance(caught.value.__cause__, ValueError)
        assert not cv.pages


def test_inspection_warns_about_unmapped_text_but_ignores_clipping():
    class Page:
        number = rotation = 0
        rect = fitz.Rect(0, 0, 20, 20)

        def get_text(self, mode, flags):
            assert not flags & (fitz.TEXT_PRESERVE_IMAGES | fitz.TEXT_CID_FOR_UNKNOWN_UNICODE)
            return {"blocks": [{"lines": [{"spans": [
                {"alpha": 255, "char_flags": 16, "text": "x\ufffd", "font": "Used"},
                {"alpha": 0, "char_flags": fitz.mupdf.FZ_STEXT_CLIPPED, "text": "clip"},
            ]}]}]}

        def get_image_info(self):
            return []

        def get_fonts(self):
            return [(1, "n/a", "Type3", "Used"), (2, "otf", "Type0", "Embedded")]

    report = inspect_page(Page())
    assert report["replacement_characters"] == 1
    assert report["visible_characters"] == 2
    assert report["hidden_characters"] == 0
    assert report["font_resources_without_files"] == []


def test_inspect_command_outputs_just_json(tmp_path, source):
    path = tmp_path / "private sample.pdf"
    path.write_bytes(source)
    result = subprocess.run(
        [sys.executable, "-m", "pdf2docx", "inspect", path, "--pages=3,1", "--zero_based_index=False"],
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "private" not in result.stdout.lower()
    with Converter(path) as cv:
        assert json.loads(result.stdout) == cv.inspect(pages=[0, 2])
    assert list(tmp_path.iterdir()) == [path]
    assert path.read_bytes() == source
