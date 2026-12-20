# -*- coding: utf-8 -*-

'''Collection of :py:class:`~pdf2docx.page.Page` instances.'''

import logging

from .RawPageFactory import RawPageFactory
from .outline import mark_headings, outline_by_page
from ..common.Collection import BaseCollection
from ..font.Fonts import Fonts
from ..errors import page_operation

logger = logging.getLogger(__name__)


class Pages(BaseCollection):
    '''A collection of ``Page``.'''

    def parse(self, fitz_doc, *, fonts=None, outline=None, finalize=False, **settings):
        '''Analyze document structure, e.g. page section, header, footer.

        Args:
            fitz_doc (fitz.Document): ``PyMuPDF`` Document instance.
            fonts (Fonts): Precomputed document font map shared by batches.
            outline (dict): Optional PDF outline shared by batches.
            finalize (bool): Finish each page and release glyph geometry before the next.
            settings (dict): Parsing parameters.
        '''
        # ---------------------------------------------
        # 0. extract fonts properties, especially line height ratio
        # ---------------------------------------------
        if fonts is None:
            fonts = Fonts.extract(fitz_doc, (p.id for p in self if not p.skip_parsing))

        if outline is None:
            outline = outline_by_page(fitz_doc, settings['heading_styles'])

        extracted = False
        words_found = False
        for page in self:
            if page.skip_parsing:
                continue
            raw = None
            try:
                with page_operation(page, "extracting", settings):
                    raw = RawPageFactory.create(page_engine=fitz_doc[page.id], backend="PyMuPDF")
                    raw.restore(**settings)
                    if not words_found and raw.raw_text.strip():
                        words_found = True
                    raw.clean_up(**settings)
                    raw.process_font(fonts, text_scale=settings["text_scale"],
                                     font_substitutions=settings["font_substitutions"])
                    page.width = raw.width
                    page.height = raw.height
                    page.float_images.reset().extend(raw.blocks.floating_image_blocks)
                    extracted = True

                if page.failed:
                    continue
                with page_operation(page, "analyzing", settings):
                    page.margin_labels = raw.take_margin_labels()
                    raw.margin = page.margin = raw.calculate_margin(**settings)
                    page.sections.extend(raw.parse_section(**settings))
                    if page.id in outline:
                        mark_headings(page, outline[page.id])
            finally:
                # The wrapper and its child collections reference each other.
                # Release the native PDF page even on extraction failures.
                if raw is not None:
                    raw.page_engine = None

            if finalize and not page.failed:
                logger.info("Parsing page %d", page.id + 1)
                with page_operation(page, "parsing", settings):
                    page.parse(_compact=True, **settings)

        if extracted and not words_found:
            logger.info("No text found. Image-only scans require OCR for editable text.")
