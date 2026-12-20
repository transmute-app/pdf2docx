"""Local full-page OCR for textless scans using PyMuPDF's Tesseract support."""

from math import ceil
from pathlib import Path

import pymupdf as fitz


def has_text(blocks):
    return any(char["c"].strip() and char["c"] != "\ufffd"
               for block in blocks for line in block.get("lines", ())
               for span in line["spans"] for char in span["chars"])


def _language_data(folder, languages):
    """Check every requested model. Tesseract can otherwise omit a language."""
    try:
        path = Path(fitz.get_tessdata(folder))
    except (OSError, RuntimeError) as error:
        raise RuntimeError(
            "OCR requires local Tesseract language data. Install the requested language "
            "and set tessdata or TESSDATA_PREFIX to its directory."
        ) from error
    for language in languages.split("+"):
        if not (path / f"{language}.traineddata").is_file():
            raise RuntimeError(f"Missing OCR language data for {language!r}. "
                               f"Set tessdata to the folder containing {language}.traineddata.")
    return str(path)


def _line_size(line):
    """Estimate one consistent point size for all words on an OCR baseline."""
    box = line["bbox"]
    horizontal = line["dir"][0] != 0
    height = box[3] - box[1] if horizontal else box[2] - box[0]
    size = height
    text = "".join(c["c"] for span in line["spans"] for c in span["chars"])
    if horizontal and len(text.strip()) >= 4 and text.isascii():
        # OCR bounds measure the ink, so a line without ascenders or
        # descenders can otherwise end up substantially smaller.
        width = fitz.get_text_length(text, fontname="helv", fontsize=1)
        if width > 0:
            size = min(1.35 * height, max(0.9 * height, (box[2] - box[0]) / width))
    return max(1, round(size * 2) / 2)


def recognize(page, settings):
    """Recognize the displayed scan, without importing invisible PDF text."""
    if not page.get_image_info():
        return []
    dpi = settings["ocr_dpi"]
    # Bound the full-page raster before allocating its color channels.
    width, height = (ceil(v * dpi / 72) for v in (page.rect.width, page.rect.height))
    if max(width, height) > 32767 or width * height > 50_000_000:
        raise ValueError("OCR raster is too large. Reduce ocr_dpi below 50 million pixels "
                         "and 32768 pixels per side.")
    language = settings["ocr_language"]
    folder = _language_data(settings["tessdata"], language)
    # Extract from the rendered page without clipping to the intermediate
    # PDF's media box. After derotation that box can cut through the text
    # on a non-square 90° or 270° scan.
    data = page.get_pixmap(dpi=dpi, annots=False).pdfocr_tobytes(
        language=language, tessdata=folder,
    )
    with fitz.open(stream=data, filetype="pdf") as pdf:
        scan = pdf[0]
        scale = fitz.Matrix(page.rect.width / scan.rect.width, page.rect.height / scan.rect.height)
        recognized = scan.get_textpage(
            matrix=scale * page.derotation_matrix, clip=fitz.INFINITE_RECT(), flags=0,
        )
        raw = recognized.extractRAWDICT(sort=settings["sort"])
    blocks = [block for block in raw["blocks"] if block.get("lines")]
    if not has_text(blocks):
        return []

    # GlyphLessFont is an invisible positioning font, not a readable Word
    # typeface. OCR can report a different em size for each word in a line.
    for block in blocks:
        for line in block["lines"]:
            line["recognized"] = True
            size = _line_size(line)
            for span in line["spans"]:
                span["font"] = "Arial"
                span["size"] = size
                span["flags"] = 0
    return blocks
