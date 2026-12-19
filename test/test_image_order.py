"""The paint order of floating images survives layout analysis and serialization."""

from io import BytesIO
from types import SimpleNamespace

from docx import Document
from docx.oxml.ns import qn
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.page.RawPageFitz import RawPageFitz


def illustrated_page(text=True, overlay=False):
    with fitz.open() as pdf:
        page = pdf.new_page(width=240, height=300)
        image = fitz.Pixmap(fitz.csRGB, (0, 0, 40, 40), False)
        image.clear_with(240)
        page.draw_rect((0, 0, 240, 300), color=None, fill=(0.3, 0.3, 0.3))
        page.draw_circle((90, 90), 40, fill=(1, 0, 0))
        page.insert_image((70, 70, 110, 110), stream=image.tobytes())
        if text:
            page.insert_text((20, 200), "Photo and caption")
        if overlay:
            page.draw_circle((90, 90), 25, fill=(0.3, 0.3, 0.3))
        return pdf.tobytes()


@pytest.mark.parametrize("mode", ["default", "batched", "restored", "workers"])
@pytest.mark.parametrize("text", [True, False])
def test_floating_background_before_photo(tmp_path, mode, text):
    source = tmp_path / "source.pdf"
    source.write_bytes(illustrated_page(text))
    target = tmp_path / "image.docx"
    with Converter(source) as converter:
        if mode == "batched":
            converter.convert_batched(target)
        elif mode == "restored":
            converter.parse(**converter.default_settings)
            data = converter.store()
            with Converter(source) as other:
                other.restore(data)
                other.make_docx(target, **other.default_settings)
        else:
            converter.convert(
                target,
                raw_exceptions=True,
                multi_processing=mode == "workers",
                cpu_count=2,
            )

    doc = Document(target)
    anchors = list(doc.element.body.iter(qn("wp:anchor")))
    assert len(anchors) == 2
    first, second = [int(node.find(qn("wp:extent")).get("cx")) for node in anchors]
    assert first > second
    assert all(node.get("behindDoc") == "1" for node in anchors)
    assert "".join(p.text for p in doc.paragraphs) == (
        "Photo and caption" if text else ""
    )


def test_foreground_overlay_stays_in_front():
    out = BytesIO()
    with Converter(stream=illustrated_page(overlay=True)) as converter:
        converter.convert(out, raw_exceptions=True)
    doc = Document(out)
    first, second = doc.element.body.iter(qn("wp:anchor"))
    assert int(first.find(qn("wp:extent")).get("cx")) < int(
        second.find(qn("wp:extent")).get("cx")
    )


def test_unrelated_and_partially_overlapping_layers_keep_their_order():
    photo = {"bbox": (10, 10, 30, 30)}
    foreground = [
        {"bbox": bounds} for bounds in [(0, 0, 12, 12), (55, 55, 60, 60), photo["bbox"]]
    ]
    engine = SimpleNamespace(get_bboxlog=lambda: [("fill-image", photo["bbox"])])
    page = RawPageFitz(page_engine=engine)
    assert page._order_pictures([photo], foreground) == [photo, *foreground]
