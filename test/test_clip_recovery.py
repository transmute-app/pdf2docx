"""Clipping a page temporarily hides text and images in the in-memory PDF."""

import pymupdf as fitz
import pytest

from pdf2docx.image.ImagesExtractor import ImagesExtractor


@pytest.fixture
def illustrated_pdf():
    with fitz.open() as doc:
        page = doc.new_page(width=240, height=280)
        page.insert_text((30, 50), "Keep the text")
        page.insert_text((30, 80), "and the image.")
        photo = fitz.Pixmap(fitz.csRGB, (0, 0, 40, 40), False)
        photo.clear_with(60)
        page.insert_image((30, 100, 80, 150), stream=photo.tobytes())
        page.draw_rect((100, 190, 120, 200))
        yield page


def state(page):
    return {xref: page.parent.xref_stream(xref) for xref in page.get_contents()}


def test_render_error_keeps_pdf_reusable(illustrated_pdf, monkeypatch):
    page = illustrated_pdf
    before = state(page)

    def fail(*args, **kwargs):
        assert state(page) != before
        raise RuntimeError("renderer failed")

    with monkeypatch.context() as m:
        m.setattr(fitz.Page, "get_pixmap", fail)
        with pytest.raises(RuntimeError, match="renderer failed"):
            ImagesExtractor(page).clip_page_to_pixmap(rm_image=True)
    assert state(page) == before
    assert "Keep the text" in page.get_text()
    assert len(page.get_image_info()) == 1


def test_recover_even_after_partially_applied_edits(illustrated_pdf, monkeypatch):
    page = illustrated_pdf
    before = state(page)
    update = fitz.Document.update_stream
    edits = []

    def interrupted(doc, xref, data):
        update(doc, xref, data)
        edits.append(xref)
        if len(edits) == 2:
            raise KeyboardInterrupt

    monkeypatch.setattr(fitz.Document, "update_stream", interrupted)
    with pytest.raises(KeyboardInterrupt):
        ImagesExtractor(page).clip_page_to_pixmap(rm_image=True)
    assert state(page) == before
    assert len(edits) == 4


def test_shared_form_is_restored_once(illustrated_pdf, monkeypatch):
    page = illustrated_pdf
    before = state(page)
    first = page.get_contents()[0]
    monkeypatch.setattr(fitz.Page, "get_xobjects", lambda self: [(first, "Form", 0, ())] * 2)
    with ImagesExtractor._hide_page_text_and_images(page, rm_text=True, rm_image=False):
        assert state(page)[first] != before[first]
    assert state(page) == before


@pytest.mark.parametrize("hide_photo", [True, False])
def test_repeat_clip_preserves_original_drawing(illustrated_pdf, hide_photo):
    page = illustrated_pdf
    before = page.get_pixmap().samples
    for _ in range(2):
        clipped = ImagesExtractor(page).clip_page_to_pixmap(rm_image=hide_photo, zoom=1)
        assert clipped.pixel(40, 110)[0] == (255 if hide_photo else 60)
        assert clipped.samples != before
        assert page.get_pixmap().samples == before
