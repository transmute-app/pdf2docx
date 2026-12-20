"""Honest page-by-page measures for a PDF exported by a Word renderer."""

import json
import subprocess
import sys

import pymupdf as fitz
import pytest

from pdf2docx import ConversionCancelled, ConversionException, Converter
from pdf2docx.page.comparison import _page_image, character_counts, page_similarity


def source(*labels, password=None, size=(320, 150), offset=0):
    options = {}
    if password:
        options = dict(encryption=fitz.PDF_ENCRYPT_AES_256, user_pw=password, owner_pw="owner")
    with fitz.open() as doc:
        for label in labels:
            page = doc.new_page(width=size[0], height=size[1])
            if label:
                page.insert_text((20 + offset, 48), label)
        return doc.tobytes(**options)


def test_identical_pages_and_absent_text():
    data = source("Private text", "")
    with Converter(stream=data) as cv:
        cv.parse(pages=0)
        layout = cv.store()
        report = cv.compare(data)
        assert cv.store() == layout
    assert json.loads(json.dumps(report)) == report
    assert "Private" not in str(report)
    assert report["page_count"] == report["selected_page_count"] == report["rendered_page_count"] == 2
    full, blank = report["pages"]
    assert full == {
        "page_index": 0, "rendered_page_index": 0, "source_size": [320, 150],
        "rendered_size": [320, 150], "ssim": 1, "character_recall": 1, "character_precision": 1,
    }
    assert blank["ssim"] == 1
    assert blank["character_recall"] is None and blank["character_precision"] is None


def test_text_changes_and_reflow_are_separate_signals():
    with Converter(stream=source("AABCD", "123", "gone", "")) as cv:
        result = cv.compare(source("abZZ", "123", "", "new", size=(340, 150), offset=60))
    edited, moved, lost, added = result["pages"]
    assert edited["character_recall"] == 2 / 5
    assert edited["character_precision"] == 2 / 4
    assert moved["character_recall"] == moved["character_precision"] == 1
    assert moved["ssim"] < 1 and moved["rendered_size"] == [340, 150]
    assert lost["character_recall"] == 0 and lost["character_precision"] is None
    assert added["character_recall"] is None and added["character_precision"] == 0


def test_character_counts_cover_compatibility_and_mixed_scripts():
    assert character_counts("ﬂ-ＯＷ ٣. שלום") == character_counts("flow٣שלום")
    assert character_counts("aab") == character_counts("baa")  # Order is deliberately excluded.


@pytest.mark.parametrize("extra", [True, False])
def test_selected_source_pages_and_unmatched_results(extra):
    with Converter(stream=source("A", "B", "C", "D")) as cv:
        selection = [-1, 1, 1] if extra else (i for i in (1, 2, 3))
        result = cv.compare(source("B", "D", "extra") if extra else source("B", "C"), pages=selection)
    assert result["selected_page_count"] == (2 if extra else 3)
    assert result["rendered_page_count"] == (3 if extra else 2)
    one, two, unmatched = result["pages"]
    assert one["page_index"] == 1 and one["rendered_page_index"] == 0
    assert one["ssim"] == two["ssim"] == 1
    assert unmatched["page_index"] == (None if extra else 3)
    assert unmatched["rendered_page_index"] == (2 if extra else None)
    assert (unmatched["source_size"] is None) == extra
    assert (unmatched["rendered_size"] is None) != extra
    assert all(unmatched[name] is None for name in ("ssim", "character_precision", "character_recall"))


def test_source_and_rendered_authentication_and_limits(tmp_path):
    encrypted = source("X", password="first")
    target = tmp_path / "second.pdf"
    target.write_bytes(source("X", password="second"))
    with Converter(stream=encrypted) as cv:
        with pytest.raises(ConversionException, match="Require password"):
            cv.compare(target)
    with Converter(stream=encrypted, password="first") as cv:
        with pytest.raises(ConversionException, match="Incorrect password"):
            cv.compare(target, rendered_password="wrong")
        with pytest.raises(ConversionCancelled):
            cv.compare(target, rendered_password="second", should_cancel=iter([False, True]).__next__)
        with pytest.raises(IndexError):
            cv.compare(target, pages=9)
        with pytest.raises(ValueError, match="timeout"):
            cv.compare(target, timeout=0)
        assert cv.compare(target, rendered_password="second")["pages"][0]["ssim"] == 1
        with pytest.raises(ValueError, match="Export"):
            cv.compare("sample.DOCX")
        with pytest.raises(ValueError, match="two PDF"):
            cv.compare(cv.fitz_doc[0].get_pixmap().tobytes())
    target.unlink()


def test_render_bounds_and_difference_image(tmp_path):
    with fitz.open(stream=source("Poster", size=(15000, 7500))) as pdf:
        image = _page_image(pdf[0], 1024)
        assert image.shape == (512, 1024, 3)
    diff = tmp_path / "diff.png"
    with fitz.open(stream=source("A", "B")) as pdf:
        assert -1 <= page_similarity(pdf[0], pdf[1], diff, max_side=None) < 1
    pixels = fitz.Pixmap(diff)
    assert (pixels.width, pixels.height) == (320, 150) and any(pixels.samples)


def test_compare_command(tmp_path):
    first, second = tmp_path / "source.pdf", tmp_path / "export.pdf"
    first.write_bytes(source("A", "B"))
    second.write_bytes(source("B"))
    result = subprocess.run(
        [sys.executable, "-m", "pdf2docx", "compare", first, second, "--pages=2", "--zero_based_index=False"],
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stderr
    with Converter(first) as cv:
        assert json.loads(result.stdout) == cv.compare(second, pages=1)
    assert set(tmp_path.iterdir()) == {first, second}
