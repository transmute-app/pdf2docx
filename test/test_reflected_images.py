"""PDF image transforms can mirror an axis as well as rotating the image."""

from io import BytesIO
from zipfile import ZipFile

from docx import Document
from docx.oxml.ns import qn
from PIL import Image
import pymupdf as fitz
import pytest

from pdf2docx import Converter


def reflected_page(page_rotation=0, horizontal=False, overlay=False):
    picture = Image.new("RGB", (160, 80), (240, 50, 50))
    picture.paste((50, 50, 240), (0, 40, 160, 80))
    stream = BytesIO()
    picture.save(stream, "JPEG", quality=96)
    with fitz.open() as pdf:
        page = pdf.new_page(width=300, height=300)
        page.insert_image((20, 30, 180, 110), stream=stream.getvalue())
        name = page.get_images()[0][7]
        matrix = "-160 0 0 80 180 190" if horizontal else "160 0 0 -80 20 270"
        pdf.update_stream(
            page.get_contents()[0], f"q {matrix} cm /{name} Do Q".encode()
        )
        if overlay:
            page.insert_text((40, 60), "Overlay")
        page.set_rotation(page_rotation)
        return pdf.tobytes(), stream.getvalue()


@pytest.mark.parametrize(
    "rotation, horizontal, expected",
    [
        (0, False, 0),
        (90, False, 90),
        (180, False, 180),
        (270, False, 270),
        (0, True, 180),
        (90, True, 270),
    ],
)
def test_reflection_precedes_page_rotation(rotation, horizontal, expected):
    data, picture = reflected_page(rotation, horizontal)
    out = BytesIO()
    with Converter(stream=data) as converter:
        converter.convert(out, raw_exceptions=True)
    with ZipFile(out) as zipfile:
        (media,) = [
            zipfile.read(f) for f in zipfile.namelist() if f.startswith("word/media/")
        ]
        assert media == picture
    doc = Document(out)
    (transform,) = doc.element.body.iter(qn("a:xfrm"))
    assert transform.get("flipV") == "1"
    assert int(transform.get("rot", "0")) == expected * 60000


@pytest.mark.parametrize("mode", ["restored", "batched", "workers"])
def test_reflected_floating_pictures_keep_the_transform(tmp_path, mode):
    data, _ = reflected_page(overlay=True)
    source = tmp_path / "picture.pdf"
    source.write_bytes(data)
    output = tmp_path / "picture.docx"
    with Converter(source) as converter:
        if mode == "batched":
            converter.convert_batched(output)
        elif mode == "restored":
            converter.parse()
            with Converter(source) as restored:
                restored.restore(converter.store())
                restored.make_docx(output)
        else:
            converter.convert(output, multi_processing=True, cpu_count=1)
    doc = Document(output)
    (anchor,) = doc.element.body.iter(qn("wp:anchor"))
    (transform,) = anchor.iter(qn("a:xfrm"))
    assert transform.get("flipV") == "1"


@pytest.mark.parametrize("rotation, top", [(0, (80, 10)), (90, (70, 80))])
def test_reencoding_reflects_the_pixels_once(rotation, top):
    data, _ = reflected_page(rotation)
    out = BytesIO()
    with Converter(stream=data) as converter:
        converter.convert(out, image_format="png", raw_exceptions=True)
    with ZipFile(out) as doc:
        (stream,) = [doc.read(n) for n in doc.namelist() if n.startswith("word/media/")]
        with Image.open(BytesIO(stream)) as image:
            assert image.getpixel(top) == pytest.approx((50, 50, 240), abs=4)
    (transform,) = Document(out).element.body.iter(qn("a:xfrm"))
    assert not transform.get("flipV")
    assert not transform.get("rot")


def test_pictures_in_a_table_stay_in_their_cells():
    from pdf2docx.common.docx import add_image

    _, raw = reflected_page()
    doc = Document()
    table = doc.add_table(1, 2)
    for col in range(2):
        p = table.cell(0, col).paragraphs[0]
        add_image(p, BytesIO(raw), 110 + 200 * col, 40, 160, 80, flip_v=True)
    output = BytesIO()
    doc.save(output)
    table = Document(output).tables[0]
    assert not table._tbl.xpath(".//wp:anchor")
    for cell in table.rows[0].cells:
        assert len(cell._tc.xpath(".//wp:inline")) == 1
        transform, = cell._tc.iter(qn("a:xfrm"))
        assert transform.get("flipV") == "1"
