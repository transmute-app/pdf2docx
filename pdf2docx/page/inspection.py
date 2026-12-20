"""Small, JSON-compatible source reports without parsing a layout."""

import pymupdf as fitz


def inspect_page(page):
    """Count extractable content. Do not keep text, image data or font files."""
    # Leave TEXT_CID_FOR_UNKNOWN_UNICODE off so unmapped glyphs show up as
    # replacement characters instead of apparently valid character codes.
    blocks = page.get_text("dict", flags=fitz.TEXT_MEDIABOX_CLIP)["blocks"]
    visible = hidden = replacements = 0
    fonts = set()
    for block in blocks:
        for line in block.get("lines", ()):
            for span in line["spans"]:
                transparent = span["alpha"] == 0
                if transparent and span["char_flags"] & fitz.mupdf.FZ_STEXT_CLIPPED:
                    continue  # Clipping paths are not an OCR layer.
                content = span["text"]
                count = sum(map(len, content.split()))
                if transparent:
                    hidden += count
                else:
                    visible += count
                replacements += content.count("\ufffd")
                if count:
                    fonts.add(span["font"])

    images = len(page.get_image_info())
    if visible:
        kind = "mixed" if images else "text"
    else:
        kind = "image" if images else "other"
    # Resources may include unused fonts. Type 3 glyphs live in PDF content
    # streams, so a missing external font file is expected for those faces.
    without_files = {name for _, ext, typ, name, *_ in page.get_fonts()
                     if ext == "n/a" and typ != "Type3"}
    return {
        "page_index": page.number,
        "width": page.rect.width,
        "height": page.rect.height,
        "rotation": page.rotation,
        "kind": kind,
        "visible_characters": visible,
        "hidden_characters": hidden,
        "replacement_characters": replacements,
        "image_count": images,
        "fonts": sorted(fonts),
        "font_resources_without_files": sorted(without_files),
    }
