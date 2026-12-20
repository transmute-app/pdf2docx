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

    def interrupted(doc, xref, data, **kwargs):
        update(doc, xref, data, **kwargs)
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


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("keep_text", [True, False])
def test_clip_placement_matches_visible_pixels(illustrated_pdf, rotation, keep_text):
    page = illustrated_pdf
    page.set_rotation(rotation)
    clip = fitz.Rect(-20, 40, 130, 300)
    raw = ImagesExtractor(page).clip_page_to_dict(clip, clip_image_res_ratio=1, keep_text=keep_text)
    assert raw["bbox"] == (0, 40, 130, 280)
    assert (raw["width"], raw["height"]) == ((240, 130) if rotation % 180 else (130, 240))
    assert tuple(clip) == (-20, 40, 130, 300)


def test_composite_extending_past_both_edges():
    with fitz.open() as doc:
        page = doc.new_page(width=300, height=200)
        for left, shade in [(-12, 30), (140, 200)]:
            pixmap = fitz.Pixmap(fitz.csRGB, (0, 0, 180, 100), False)
            pixmap.clear_with(shade)
            page.insert_image((left, 20, left + 180, 120), stream=pixmap.tobytes())
        picture, = ImagesExtractor(page).extract_images()
        assert picture["bbox"] == (0, 20, 300, 120)
        pixmap = fitz.Pixmap(picture["image"])
        assert pixmap.pixel(139, 50)[0] == 30
        assert pixmap.pixel(140, 50)[0] == 200


def test_off_page_clip_is_rejected_without_modifying_input(illustrated_pdf):
    page = illustrated_pdf
    before = state(page)
    with pytest.raises(ValueError, match="intersect the page"):
        ImagesExtractor(page).clip_page_to_dict(fitz.Rect(300, 300, 400, 400))
    assert state(page) == before


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_filtered_display_lists_preserve_crop_pixels_and_restore_before_rendering(
        illustrated_pdf, monkeypatch, rotation):
    page = illustrated_pdf
    page.set_rotation(rotation)
    renderer = ImagesExtractor(page)
    before = state(page)
    clips = [
        (fitz.Rect(5, 10, 120, 150), False, 1),
        (fitz.Rect(5, 10, 120, 150), True, 1),
        (fitz.Rect(18, 15, 130, 210), True, 1.5),
        (fitz.Rect(-10, 100, 201, 310), False, 2),
    ]
    expected = [renderer.clip_page_to_pixmap(box, hide, zoom).samples for box, hide, zoom in clips]
    original = fitz.Page.get_displaylist
    edits = []

    def track(self, *args, **kwargs):
        edits.append(state(self))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(fitz.Page, "get_displaylist", track)
    with renderer.reuse_clips():
        for (box, hide, zoom), samples in zip(clips, expected, strict=True):
            actual = renderer.clip_page_to_pixmap(box, hide, zoom)
            assert actual.samples == samples
            assert state(page) == before
    assert len(edits) == 2
    assert before != edits[0] != edits[1] != before


@pytest.mark.parametrize("stage", ["record", "replay"])
def test_interrupted_group_discards_native_lists_and_restores_streams(illustrated_pdf, monkeypatch, stage):
    page = illustrated_pdf
    before = state(page)
    renderer = ImagesExtractor(page)

    def interrupt(*args, **kwargs):
        # A display list replay takes place after stream restoration.
        assert (state(page) == before) == (stage == "replay")
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        if stage == "record":
            patch.setattr(fitz.Page, "get_displaylist", interrupt)
        else:
            patch.setattr(fitz.DisplayList, "get_pixmap", interrupt)
        with pytest.raises(KeyboardInterrupt), renderer.reuse_clips():
            renderer.clip_page_to_pixmap(rm_image=True)
    assert state(page) == before
    assert renderer._display_lists is None
    assert renderer.clip_page_to_pixmap(zoom=1).pixel(40, 110)[0] == 60


def test_session_is_lazy_and_later_edits_are_visible(illustrated_pdf, monkeypatch):
    page = illustrated_pdf
    renderer = ImagesExtractor(page)
    original = fitz.Page.get_displaylist
    recorded = []

    def track(self, *args, **kwargs):
        recorded.append(self.number)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(fitz.Page, "get_displaylist", track)
    assert len(renderer.extract_images()) == 1  # native photo needs no composite
    assert not recorded
    with renderer.reuse_clips():
        assert renderer.clip_page_to_pixmap(zoom=1).pixel(179, 185)[0] == 255
    page.draw_rect((160, 170, 190, 200), fill=(0, 0, 0))
    with renderer.reuse_clips():
        assert renderer.clip_page_to_pixmap(zoom=1).pixel(179, 185)[0] == 0
    assert recorded == [0, 0]


def test_many_overlapping_image_groups_share_one_filtered_page(illustrated_pdf, monkeypatch):
    page = illustrated_pdf
    image = fitz.Pixmap(fitz.csRGB, (0, 0, 24, 24), False)
    for row in range(4):
        y = 25 + 50*row
        for x, color in [(100, 32), (120, 90)]:
            image.clear_with(color)
            page.insert_image((x, y, x+36, y+36), stream=image.tobytes())
    before = state(page)
    original = fitz.Page.get_displaylist
    calls = []

    def track(self, *args, **kwargs):
        calls.append(self.number)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(fitz.Page, "get_displaylist", track)
    results = ImagesExtractor(page).extract_images()
    assert state(page) == before
    assert len(results) == 5
    assert calls == [0]
