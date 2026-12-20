# -*- coding: utf-8 -*-

'''Collection of :py:class:`~pdf2docx.page.Page` instances.'''

import logging

from .RawPageFactory import RawPageFactory
from .line_numbers import separate_line_numbers
from .photo_labels import take_photo_labels
from .running import find_running_text, reserve_margins, separate_running_text
from .outline import mark_headings, outline_by_page
from ..common.Collection import BaseCollection
from ..font.Fonts import Fonts
from ..errors import page_operation

logger = logging.getLogger(__name__)


def _finalize_page(page, settings, *, compact):
    logger.info("Parsing page %d", page.id + 1)
    with page_operation(page, "parsing", settings):
        page.parse(_compact=compact, **settings)


class Pages(BaseCollection):
    '''A collection of ``Page``.'''

    def parse(self, fitz_doc, *, fonts=None, outline=None, running=None, finalize=False,
              compact=True, **settings):
        '''Analyze document structure, e.g. page section, header, footer.

        Args:
            fitz_doc (fitz.Document): ``PyMuPDF`` Document instance.
            fonts (Fonts): Precomputed document font map shared by batches.
            outline (dict): Optional PDF outline shared by batches.
            running (dict): Optional repeated labels from the full selection.
            finalize (bool): Finish each page before analyzing the next.
            compact (bool): Release character positions when finishing a page.
            settings (dict): Parsing parameters.
        '''
        # ---------------------------------------------
        # 0. extract fonts properties, especially line height ratio
        # ---------------------------------------------
        if fonts is None:
            fonts = Fonts.extract(fitz_doc, (p.id for p in self if not p.skip_parsing))

        if outline is None:
            outline = outline_by_page(fitz_doc, settings['heading_styles'])

        if running is None:
            running = find_running_text(fitz_doc, (p.id for p in self if not p.skip_parsing), settings)

        extracted = False
        words_found = False
        for page in self:
            if page.skip_parsing:
                continue
            raw = None
            try:
                with page_operation(page, "extracting", settings):
                    raw = RawPageFactory.create(page_engine=fitz_doc[page.id], backend="PyMuPDF")
                    raw.restore(_glyph_names=fonts.glyph_names, _scaled_fonts=fonts.scaled_fonts, **settings)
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
                    page.header = page.footer = ""
                    page.running = {}
                    page.running_rules = {}
                    if running.get(page.id):
                        separate_running_text(raw, page, running[page.id], settings["headers_footers"])
                    page.margin_labels = take_photo_labels(raw)
                    page.margin_labels.extend(raw.take_margin_labels())
                    page.line_number_start = None
                    if settings["line_numbers"] != "off" and not page.margin_labels:
                        start = separate_line_numbers(raw)
                        if settings["line_numbers"] == "word":
                            page.line_number_start = start
                    # Detached labels must not keep the extraction page and all
                    # of its unparsed blocks alive through their parent links.
                    for row in (page.margin_labels, *page.running.values()):
                        for line in row:
                            line.parent = None
                    raw.margin = page.margin = reserve_margins(page, raw.calculate_margin(**settings))
                    page.sections.extend(raw.parse_section(**settings))
                    if page.id in outline:
                        mark_headings(page, outline[page.id])
            finally:
                # The wrapper and its child collections reference each other.
                # Release the native PDF page even on extraction failures.
                if raw is not None:
                    raw.page_engine = None

            if finalize and not page.failed:
                _finalize_page(page, settings, compact=compact)

        if extracted and not words_found:
            logger.info("No text found. Image-only scans require OCR for editable text.")

    def _finalize(self, settings):
        for page in self:
            if not page.skip_parsing and not page.failed:
                _finalize_page(page, settings, compact=False)
