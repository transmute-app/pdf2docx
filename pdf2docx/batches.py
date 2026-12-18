"""Render successive pdf2docx page ranges into a single Word document."""

# Adapted from transmute-app/transmute, backend/converters/docx_batches.py.
# Copyright (c) 2026 Chase Roohms. MIT License.
import gc
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from docx import Document
from docx.image.image import Image
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PackURI
from docx.opc.part import Part

from .font.Fonts import Fonts
from .page.Page import Page
from .page.Pages import Pages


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

    part.get_or_add_image = get_or_add_image


def _append_batch(pdf, document, indexes: range, fonts: Fonts, options: dict) -> None:
    pages = Pages([Page(id=i, skip_parsing=False) for i in indexes])
    pages.parse(pdf, fonts=fonts, **options)
    for page in pages:
        page.parse(**options)
        page.make_docx(document)
        # A blank first page needs a paragraph so the next page starts a section.
        if page.id == 0 and not document.paragraphs:
            document.add_paragraph()


def convert_batches(pdf, output: Path, batch_size: int, options: dict) -> None:
    fonts = Fonts.extract(pdf)
    options.update(raw_exceptions=True, ignore_page_error=False)
    with TemporaryDirectory(dir=output.parent) as scratch:
        directory = Path(scratch)
        document = Document()
        _spool_images(document, directory)
        for start in range(0, len(pdf), batch_size):
            indexes = range(start, min(start + batch_size, len(pdf)))
            _append_batch(pdf, document, indexes, fonts, options)
            # Layout objects have cyclic parent links holding large bitmaps.
            gc.collect()

        staged = directory / "result.docx"
        document.save(str(staged))
        staged.replace(output)
