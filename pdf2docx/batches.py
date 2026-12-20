"""Render successive pdf2docx page ranges into a single Word document."""

# Adapted from transmute-app/transmute, backend/converters/docx_batches.py.
# Copyright (c) 2026 Chase Roohms. MIT License.
import gc
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO

import pymupdf as fitz
from docx import Document
from docx.image.image import Image
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PackURI
from docx.opc.part import Part

from .common.docx import finish_document, save_staged_docx
from .font.Fonts import Fonts
from .errors import page_operation
from .page.Page import Page
from .page.Pages import Pages
from .page.outline import outline_by_page
from .page.running import find_running_text
from .table.word import render_page


class _DiskImage(Part):
    """The DOCX package writer reads each part's blob once when saving."""

    def __init__(self, path: Path, content_type: str):
        super().__init__(PackURI(f"/word/media/{path.name}"), content_type)
        self.path = path

    @property
    def blob(self) -> bytes:
        return self.path.read_bytes()


def _spool_images(document, directory: Path) -> None:
    # python-docx normally retains every image's bytes in the document until
    # save(). Override only this document's image lookup, keeping its native
    # relationship and drawing ID management across all batches.
    part = document.part
    relationships: dict[bytes, str] = {}

    def get_or_add_image(image_descriptor):
        image = Image.from_file(image_descriptor)
        key = sha256(image.blob).digest()
        if key not in relationships:
            path = directory / f"image{len(relationships) + 1}.{image.ext}"
            path.write_bytes(image.blob)
            relationships[key] = part.relate_to(
                _DiskImage(path, image.content_type), RT.IMAGE
            )
        return relationships[key], image

    def spool_layer(name, image):
        path = directory / name
        path.write_bytes(image.blob)
        return _DiskImage(path, image.content_type)

    part._pdf2docx_spool_layer = spool_layer
    part.get_or_add_image = get_or_add_image


def _append_batch(pdf, document, indexes, fonts: Fonts, outline, running, options: dict,
                  start, total, on_progress):
    pages = Pages([Page(id=i, skip_parsing=False) for i in indexes])
    pages.parse(pdf, fonts=fonts, outline=outline, running=running, finalize=True, **options)
    for completed, page in enumerate(pages, start + 1):
        with page_operation(page, "rendering", options):
            render_page(page, document, options)
        if on_progress is not None:
            on_progress(completed, total)


def convert_batches(pdf, output: Path | BinaryIO, batch_size: int, options: dict, indexes,
                    on_progress=None, *, clear_mupdf_cache: bool = False) -> None:
    fonts = Fonts.extract(pdf, indexes)
    outline = outline_by_page(pdf, options["heading_styles"])
    running = find_running_text(pdf, indexes, options)
    options["ignore_page_error"] = False
    parent = output.parent if isinstance(output, Path) else None
    with TemporaryDirectory(dir=parent) as scratch:
        directory = Path(scratch)
        document = Document()
        _spool_images(document, directory)
        total = len(indexes)
        for start in range(0, total, batch_size):
            batch = indexes[start:start + batch_size]
            try:
                _append_batch(pdf, document, batch, fonts, outline, running, options,
                              start, total, on_progress)
            finally:
                # Layout objects have cyclic parent links holding large bitmaps.
                gc.collect()
                if clear_mupdf_cache:
                    # MuPDF's resource store is shared by documents in this process.
                    fitz.TOOLS.store_shrink(100)

        finish_document(document, options)
        save_staged_docx(document, output, directory)
