"""Directly supplied image blocks follow the same layout path as PDF blocks."""

import pymupdf as fitz

from pdf2docx.image.ImageBlock import ImageBlock
from pdf2docx.page.RawPageFitz import RawPageFitz


def picture(box, name):
    image = fitz.Pixmap(fitz.csRGB, (0, 0, 20, 25), False)
    image.clear_with(65)
    block = ImageBlock({"image": image.tobytes(), "width": 20, "height": 25, "description": name})
    block.update_bbox(box)
    return block


def clean(blocks):
    raw = RawPageFitz()
    raw.width = raw.height = 200
    raw.blocks.extend(blocks)
    raw.blocks.clean_up(1.0, 0.9)
    return raw.blocks


def test_inline_image_block_preserves_placement_and_metadata():
    box = (15, 60, 35, 85)
    image = picture(box, "figure")
    blocks = clean([image])
    line, = blocks
    span, = line.image_spans
    assert span.image == image.image and span.description == "figure"
    assert tuple(span.bbox) == tuple(line.bbox) == tuple(image.bbox) == box
    assert not blocks.floating_image_blocks


def test_floating_image_does_not_reenter_inline_flow():
    image = picture((25, 30, 45, 55), "background")
    image.set_float_image_block()
    inline = picture((70, 80, 90, 105), "detail")
    blocks = clean([image, inline])
    assert blocks.floating_image_blocks == [image]
    assert image.parent is None
    assert [s.description for line in blocks for s in line.image_spans] == ["detail"]


def test_adjacent_direct_images_use_the_existing_slide_layout():
    first = picture((0, 0, 100, 200), "left")
    second = picture((100, 0, 200, 200), "right")
    blocks = clean([first, second])
    assert not blocks
    floats = blocks.floating_image_blocks
    assert [image.description for image in floats] == ["left", "right"]
    assert [tuple(image.bbox) for image in floats] == [tuple(first.bbox), tuple(second.bbox)]


def test_floating_tiles_keep_the_page_origin_without_empty_lines():
    raw = RawPageFitz()
    raw.width = raw.height = 200
    raw.blocks.extend([picture((0, 0, 100, 200), "left"), picture((100, 0, 200, 200), "right")])
    raw.blocks.clean_up(1.0, 0.9)
    left, _, top, _ = raw.calculate_margin(page_margin_factor_top=0.5, page_margin_factor_bottom=0.5)
    assert left == top == 0
    assert not raw.text
    assert not raw.blocks


def test_duplicate_text_does_not_reach_font_processing_twice():
    raw = RawPageFitz()
    raw.width = raw.height = 200
    with fitz.open() as pdf:
        page = pdf.new_page(width=200, height=200)
        page.insert_text((40, 80), "Keep once")
        text = page.get_text("rawdict")["blocks"][0]
    raw.blocks.restore([text, text])
    assert len(raw.blocks) == 2
    raw.blocks.clean_up(1.0, 0.9)
    assert len(raw.blocks) == 1
    assert raw.text == "Keep once"
