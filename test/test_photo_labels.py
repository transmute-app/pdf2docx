"""Vertical labels on photos must not make the following caption a table."""

from io import BytesIO
from zipfile import ZipFile

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.page.photo_labels import _along_edge


def photo(*, rotation=90, side="right", backing=True, picture=True, label="© Studio North",
          rule=False, link=False, short=False, pair=False, faint=False, alone=False):
    with fitz.open() as doc:
        page = doc.new_page(width=400, height=310)
        if not alone:
            page.insert_text((40, 40), "Photo album", fontsize=16)
            page.insert_text((40, 270), "The first week of April.", fontsize=11)
        pix = fitz.Pixmap(fitz.csRGB, (0, 0, 280, 166))
        pix.clear_with(92)
        if picture:
            page.insert_image((46, 70, 326, 236), pixmap=pix)
        x = {"left": 49, "right": 302 if pair else 310, "center": 200}[side]
        strip = fitz.Rect(x, 110, x+(21 if pair else 13), 186)
        if backing:
            page.draw_rect(strip, color=None, fill=(0, 0, 0), fill_opacity=0.75)
        if rule:
            page.draw_line((45, 150), (335, 150), width=0.7)
        if link:
            page.insert_link({"kind": fitz.LINK_URI, "from": strip, "uri": "https://example.org"})
        start = 183 if rotation == 90 else 113
        position = x+10 if rotation == 90 else x+3
        page.insert_text((position, start), "Hi" if short else label, fontsize=8, rotate=rotation,
                         color=(0, 0, 0) if faint else (1, 1, 1))
        if pair:
            page.insert_text((position+8, start), "April", fontsize=7, rotate=rotation, color=(1, 1, 1))
        return doc.tobytes()


@pytest.mark.parametrize("settings,direction", [
    ({}, "btLr"), ({"side": "left", "rotation": 270}, "tbRl"),
    ({"pair": True}, "btLr"), ({"alone": True}, "btLr"),
])
@pytest.mark.parametrize("mode", ["direct", "batch", "restore", "worker"])
def test_credit_uses_a_page_frame_and_keeps_the_backing(tmp_path, mode, settings, direction):
    source = photo(**settings)
    out = tmp_path / "album.docx"
    with Converter(stream=source) as pdf:
        if mode == "batch":
            pdf.convert_batched(out)
        elif mode == "restore":
            pdf.convert(out)
            restored = tmp_path / "restored.docx"
            with Converter(stream=source) as other:
                other.restore(pdf.store())
                other.make_docx(restored)
            with ZipFile(out) as a, ZipFile(restored) as b:
                assert a.read("word/document.xml") == b.read("word/document.xml")
        else:
            pdf.convert(out, multi_processing=mode == "worker", cpu_count=1)
        assert not pdf.extract_tables(extract_stream_table=True)

    doc = Document(out)
    assert not doc.tables
    body = doc.element.body
    labels = ["© Studio North", "April"] if settings.get("pair") else ["© Studio North"]
    frames = body.xpath("./w:p[w:pPr/w:framePr]")
    assert len(frames) == len(labels)
    for frame, label in zip(frames, labels, strict=True):
        assert frame.xpath("./w:pPr/w:textDirection/@w:val") == [direction]
        assert frame.xpath("./w:pPr/w:framePr/@w:hAnchor") == ["page"]
        assert frame.xpath("./w:pPr/w:framePr/@w:wrap") == ["none"]
        assert frame.xpath("./w:r/w:t/text()") == [label]
        assert frame.xpath("./w:r/w:rPr/w:shd/@w:fill") == ["000000"]
        assert frame.xpath("./w:r/w:rPr/w:color/@w:val") == ["FFFFFF"]
    assert len(body.xpath(".//wp:anchor")) == 1
    assert len(body.xpath(".//w:t")) == len(labels) + (0 if settings.get("alone") else 2)


@pytest.mark.parametrize("settings", [
    {"backing": False}, {"picture": False}, {"side": "center"}, {"rule": True},
    {"link": True}, {"short": True}, {"faint": True},
])
def test_interior_labels_links_and_ruled_grids_stay_in_the_body(settings):
    out = BytesIO()
    with Converter(stream=photo(**settings)) as pdf:
        pdf.convert(out)
        assert not pdf.pages[0].margin_labels
    body = Document(out).element.body
    assert not body.xpath(".//w:framePr")
    assert ("Hi" if settings.get("short") else "© Studio North") in "".join(body.xpath(".//w:t/text()"))


@pytest.mark.parametrize("strip,expected", [
    ((9, 20, 20, 135), True), ((2, 20, 20, 135), False), ((10, 10, 45, 145), False),
    ((10, 10, 18, 185), False), ((56, 22, 64, 132), False), ((163, 28, 175, 87), True),
])
def test_allow_minor_spill_at_the_photo_edge(strip, expected):
    assert _along_edge(fitz.Rect(strip), fitz.Rect(10, 10, 176, 160)) is expected


@pytest.mark.parametrize("rotation", [90, 270])
def test_credit_with_right_to_left_text_keeps_its_direction(rotation):
    with fitz.open() as pdf:
        page = pdf.new_page(width=360, height=240)
        pix = fitz.Pixmap(fitz.csRGB, (0, 0, 270, 180))
        pix.clear_with(99)
        page.insert_image((45, 30, 315, 210), pixmap=pix)
        page.draw_rect((297, 70, 313, 180), color=None, fill=(0, 0, 0))
        page.insert_htmlbox(
            fitz.Rect(299, 70, 311, 180),
            '<div dir="rtl" style="font-size:8pt;color:white">צילום ירושלים תל אביב</div>',
            rotate=rotation,
        )
        data = pdf.tobytes()
    out = BytesIO()
    with Converter(stream=data) as cv:
        cv.convert(out)
        label, = cv.pages[0].margin_labels
        height = label.bbox.height
    frame, = Document(out).element.body.xpath("./w:p[w:pPr/w:framePr]")
    assert frame.xpath("./w:pPr/w:bidi")
    assert frame.xpath("./w:pPr/w:jc/@w:val") == ["right"]
    assert int(frame.xpath("./w:pPr/w:framePr/@w:h")[0]) == round(20 * 1.2 * height)
    assert "".join(frame.xpath("./w:r/w:t/text()")) == "צילום ירושלים תל אביב"
