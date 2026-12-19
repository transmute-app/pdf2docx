# -*- coding: utf-8 -*-

'''
A wrapper of PyMuPDF Page as page engine.
'''

import pymupdf as fitz
import logging
from .RawPage import RawPage
from ..image.ImagesExtractor import ImagesExtractor
from ..image.ImageSettings import ImageSettings
from ..image.Charts import extract_charts
from ..shape.Paths import Paths
from ..common.constants import FACTOR_A_HALF, xml_text
from ..common.share import (RectType, debug_plot, rgb_value)
from ..common.algorithm import get_area

logger = logging.getLogger(__name__)


class RawPageFitz(RawPage):
    '''A wrapper of ``fitz.Page`` to extract source contents.'''

    def extract_raw_dict(self, **settings):
        raw_dict = {}
        if not self.page_engine: return raw_dict

        # actual page size
        # `self.page_engine` is the `fitz.Page`.
        *_, w, h = self.page_engine.rect # always reflecting page rotation
        raw_dict.update({ 'width' : w, 'height': h })
        self.width, self.height = w, h

        # pre-processing layout elements. e.g. text, images and shapes
        text_blocks = self._preprocess_text(**settings)
        image_blocks = self._preprocess_images(**settings)
        drawings = self.page_engine.get_cdrawings()
        hyperlinks = self._preprocess_hyperlinks(drawings)
        drawings, text_blocks, charts = extract_charts(
            self.page_engine, drawings, text_blocks, image_blocks, hyperlinks, settings
        )
        shapes, images = self._preprocess_shapes(drawings, **settings)
        images.extend(charts)
        pictures = self._order_pictures(image_blocks, images)
        if hyperlinks and pictures and not self.page_engine.rotation:
            pictures = self._remove_link_strips(pictures, hyperlinks, text_blocks)
        raw_dict['blocks'] = text_blocks + pictures
        raw_dict['shapes'] = shapes + hyperlinks

        return raw_dict
    

    @staticmethod
    def _repair_type3_bounds(line):
        """Repair implausibly tall Type 3 text before page rotation and grouping."""
        if line.get("dir") != (1, 0):
            return
        changed = False
        for span in line["spans"]:
            if not span["font"].startswith("Type3 "):
                continue
            x0, y0, x1, y1 = span["bbox"]
            size = span["size"]
            if size <= 0 or y1 - y0 <= 3 * size or not span.get("chars"):
                continue
            # Some PDF producers report the font's entire coordinate space
            # below the baseline. Match PyMuPDF's text trace height while
            # preserving the exact horizontal advances for table assignment.
            ascent, descent = span["ascender"], span["descender"]
            if not ascent > 0 >= descent:
                continue
            above = size * ascent / (ascent - descent)
            top, bottom = float("inf"), float("-inf")
            for char in span["chars"]:
                left, _, right, _ = char["bbox"]
                y = char["origin"][1] - above
                char["bbox"] = (left, y, right, y + size)
                top, bottom = min(top, y), max(bottom, y + size)
            span["bbox"] = (x0, top, x1, bottom)
            changed = True
        if changed:
            bounds = fitz.Rect()
            for span in line["spans"]:
                bounds |= fitz.Rect(span["bbox"])
            line["bbox"] = tuple(bounds)


    def _preprocess_text(self, **settings):
        '''Extract page text and identify hidden text. 
        
        NOTE: All the coordinates are relative to un-rotated page.

            https://pymupdf.readthedocs.io/en/latest/page.html#modifying-pages
            https://pymupdf.readthedocs.io/en/latest/functions.html#Page.get_texttrace
            https://pymupdf.readthedocs.io/en/latest/textpage.html
        '''
        ocr = settings['ocr']

        # all text blocks no matter hidden or not
        sort = settings.get('sort')
        raw = self.page_engine.get_text(
                'rawdict',
                flags=0
                    | fitz.TEXT_MEDIABOX_CLIP
                    | fitz.TEXT_CID_FOR_UNKNOWN_UNICODE
                    ,
                sort=sort,
                )
        text_blocks = raw.get('blocks', [])
        for block in text_blocks:
            for line in block.get("lines", []):
                self._repair_type3_bounds(line)

        # potential UnicodeDecodeError issue when trying to filter hidden text:
        # https://github.com/dothinking/pdf2docx/issues/144
        # https://github.com/dothinking/pdf2docx/issues/155
        try:
            spans = self.page_engine.get_texttrace()
        except SystemError:
            logger.warning('Ignore hidden text checking due to UnicodeDecodeError in upstream library.')
            spans = []
        
        if not spans: return text_blocks

        # ignore hidden text if ocr=0, while extract only hidden text if ocr=2
        if ocr==2:
            f = lambda span: span['type']!=3  # find displayed text and ignore it
        else:
            f = lambda span: span['type']==3  # find hidden text and ignore it
        filtered_spans = list(filter(f, spans))
        
        def span_area(bbox):
            x0, y0, x1, y1 = bbox
            return (x1-x0) * (y1-y0)

        # filter blocks by checking span intersection: mark the entire block if 
        # any span is matched
        blocks = []
        for block in text_blocks:
            intersected = False
            for line in block['lines']:
                for span in line['spans']:
                    for filter_span in filtered_spans:
                        intersected_area = get_area(span['bbox'], filter_span['bbox'])
                        if intersected_area / span_area(span['bbox']) >= FACTOR_A_HALF \
                            and span['font']==filter_span['font']:
                            intersected = True
                            break
                    if intersected: break # skip further span check if found
                if intersected: break     # skip further line check

            # keep block if no any intersection with filtered span
            if not intersected: blocks.append(block)

        return blocks


    def _preprocess_images(self, **settings):
        '''Extract image blocks. Image block extracted by ``page.get_text('rawdict')`` doesn't 
        contain alpha channel data, so it has to get page images by ``page.get_images()`` and 
        then recover them. Note that ``Page.get_images()`` contains each image only once, i.e., 
        ignore duplicated occurrences.
        '''
        # ignore image if ocr-ed pdf: get ocr-ed text only
        if settings['ocr'] == 2 or settings['ignore_images']:
            return []
        
        extractor = ImagesExtractor(self.page_engine, ImageSettings.from_settings(settings))
        return extractor.extract_images(settings['clip_image_res_ratio'])


    def _order_pictures(self, bitmaps, vectors):
        """Emit rasterized backgrounds before the images painted over them.

        Word also uses document order for overlapping anchors. Only move a
        containing vector layer if the PDF painted the bitmap after the paths
        in that area. A later overlay may deliberately obscure part of it.
        """
        if not bitmaps or not vectors:
            return bitmaps + vectors

        paint = self.page_engine.get_bboxlog()
        images = {tuple(round(v, 1) for v in box): i
                  for i, (kind, box) in enumerate(paint) if kind == "fill-image"}
        paths = [(i, fitz.Rect(box)) for i, (kind, box) in enumerate(paint)
                 if kind in ("fill-path", "stroke-path", "fill-shade")]
        backgrounds, overlays = [], []
        for vector in vectors:
            bounds = fitz.Rect(vector["bbox"])
            covered = [fitz.Rect(item["bbox"]) for item in bitmaps
                       if bounds.intersects(item["bbox"])]

            def painted_last(box):
                index = images.get(tuple(round(v, 1) for v in box))
                return (index is not None and bounds.contains(box) and bounds != box
                        and not any(i > index and path.intersects(box) for i, path in paths))

            if covered and all(painted_last(box) for box in covered):
                backgrounds.append(vector)
            else:
                overlays.append(vector)
        return backgrounds + bitmaps + overlays

    def _preprocess_shapes(self, drawings, **settings):
        '''Identify iso-oriented paths and convert vector graphic paths to pixmap.'''
        paths = self._init_paths(drawings, **settings)
        if settings["ignore_images"]:
            # Preserve table borders, cell fills and text decoration without
            # rasterizing the page to locate or clip vector pictures.
            return paths.to_shapes(), []
        return paths.to_shapes_and_images(
            settings['min_svg_gap_dx'], 
            settings['min_svg_gap_dy'], 
            settings['min_svg_w'], 
            settings['min_svg_h'], 
            settings['clip_image_res_ratio'], ImageSettings.from_settings(settings))
    

    @debug_plot('Source Paths')
    def _init_paths(self, drawings, **settings):
        '''Initialize Paths based on drawings extracted with PyMuPDF.'''
        return Paths(parent=self).restore(drawings)
    

    def _preprocess_hyperlinks(self, drawings):
        """Use the color of a matching underline when the PDF reports black text."""
        hyperlinks = []
        for link in self.page_engine.get_links():
            if link["kind"] != fitz.LINK_URI or not link.get("uri"):
                continue
            uri = link["uri"]
            if xml_text(uri) != uri:
                # Never rewrite a malformed destination. Keep its visible text.
                continue
            rect = link["from"]
            color = 0
            for drawing in drawings:
                fill = drawing.get("fill")
                if not fill:
                    continue
                strip = fitz.Rect(drawing["rect"])
                if self._underline_overlap(strip, rect) >= rect.width * 0.7:
                    value = rgb_value(fill)
                    if value not in (0, 0xFFFFFF):
                        color = value
                        break
            hyperlinks.append({
                "type": RectType.HYPERLINK.value,
                "bbox": tuple(rect),
                "uri": uri,
                "color": color,
            })
        return hyperlinks

    @staticmethod
    def _underline_overlap(strip, rect):
        """Horizontal overlap in points for a narrow strip near the baseline."""
        if (strip.is_empty or rect.is_empty or strip.height > 3.5 or
                strip.width < max(8, 4 * strip.height) or
                abs(strip.y0 - rect.y1) > max(1.5, 0.4 * rect.height)):
            return 0
        return max(0, min(strip.x1, rect.x1) - max(strip.x0, rect.x0))

    @classmethod
    def _remove_link_strips(cls, pictures, hyperlinks, blocks):
        """Avoid drawing the same underline as both a Word style and an image."""
        lines = [fitz.Rect(line["bbox"]) for block in blocks for line in block.get("lines", [])]
        links = [fitz.Rect(link["bbox"]) for link in hyperlinks]
        links = [rect for rect in links if any(rect.intersects(line) for line in lines)]
        links.sort(key=lambda rect: rect.x0)
        result = []
        for picture in pictures:
            strip = fitz.Rect(picture["bbox"])
            # One decorative path can run underneath several adjacent links.
            covered = 0
            left = strip.x0
            for rect in links:
                if cls._underline_overlap(strip, rect):
                    right = min(rect.x1, strip.x1)
                    covered += max(0, right - max(left, rect.x0))
                    left = max(left, right)
            if not covered or covered < strip.width * 0.7:
                result.append(picture)
        return result
