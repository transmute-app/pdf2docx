# -*- coding: utf-8 -*-

'''
A wrapper of PyMuPDF Page as page engine.
'''

from math import floor

import pymupdf as fitz
from .RawPage import RawPage
from .ocr import has_text, recognize
from .rtl import logical_lines
from .contents import bounds, contents_leaders
from ..settings import layout_settings
from ..font.glyphs import recover_glyphs
from ..font.scaled import repair_scaled_text
from ..image.ImagesExtractor import ImagesExtractor
from ..image.ImageSettings import ImageSettings
from ..image.Charts import extract_charts
from ..image.Equations import extract_equations
from ..image.Gradients import extract_gradients
from ..image.PrinterMarks import extract_printer_marks
from ..shape.Paths import Paths, displayed_drawings
from ..common.constants import valid_link_uri
from ..common.share import RectType, debug_plot, rect_coords, rgb_value, snap_direction


def _condensed_spacing(span):
    """Estimate tracking before rounding page coordinates to tenths of a point.

    A glyph box includes its natural advance. PDF Tc and TJ can position
    the next glyph slightly inside that box. A small, repeated reduction
    across a line adds up to whole words wrapping in an editable paragraph.
    """
    chars = span.get("chars", ())
    if len(chars) < 8 or span["font"].startswith("Type3 "):
        return 0
    width = 0.0
    total = 0.0
    overlaps = 0
    previous = None
    for char in chars:
        left, _, right, _ = char["bbox"]
        if right <= left or len(char["c"]) != 1 or char["c"] in "\u200b\ufffd":
            return 0
        if previous is not None:
            gap = left - previous
            if abs(gap) > 0.15 * span["size"]:
                return 0
            total += gap
            overlaps += gap < -0.025
        width += right - left
        previous = right

    count = len(chars) - 1
    # Avoid turning a few kerned pairs or overlapping text into tracking.
    if overlaps * 3 < count or not -0.09 * width < total < -0.035 * count:
        return 0
    # Word stores whole twips. Round toward the narrower width, allowing
    # for small floating-point errors at exact twip boundaries.
    return floor(20 * total / count + 0.001) / 20


class RawPageFitz(RawPage):
    '''A wrapper of ``fitz.Page`` to extract source contents.'''

    def extract_raw_dict(self, **settings):
        raw_dict: dict = {}
        if not self.page_engine: return raw_dict

        # actual page size
        # `self.page_engine` is the `fitz.Page`.
        *_, w, h = self.page_engine.rect # always reflecting page rotation
        raw_dict.update({ 'width' : w, 'height': h })
        self.width, self.height = w, h

        # pre-processing layout elements. e.g. text, images and shapes
        settings = layout_settings(settings)
        text_blocks = self._preprocess_text(**settings)
        if settings["ocr"] == 1 and not has_text(text_blocks):
            recognized = recognize(self.page_engine, settings)
            if recognized:
                # The full-page scan would otherwise cover its editable words.
                raw_dict["blocks"] = recognized
                raw_dict["shapes"] = self._preprocess_hyperlinks([])
                return raw_dict
        image_blocks = self._preprocess_images(**settings)
        drawings = displayed_drawings(self.page_engine.get_cdrawings(), self.page_engine)
        hyperlinks = self._preprocess_hyperlinks(drawings)
        if hyperlinks and not self.page_engine.rotation:
            text_blocks, drawings = contents_leaders(text_blocks, drawings, hyperlinks)
        drawings, printer_marks = extract_printer_marks(
            self.page_engine, drawings, text_blocks, image_blocks, hyperlinks, settings
        )
        drawings, text_blocks, figures = extract_charts(
            self.page_engine, drawings, text_blocks, image_blocks, hyperlinks, settings
        )
        if settings.get("rasterize_equations"):
            drawings, text_blocks, equations = extract_equations(
                self.page_engine, drawings, text_blocks, image_blocks + figures, hyperlinks, settings
            )
            figures.extend(equations)
        drawings, gradients = extract_gradients(self.page_engine, drawings, settings)
        shapes, images = self._preprocess_shapes(drawings, **settings)
        images.extend(figures)
        images.extend(printer_marks)
        pictures = self._order_pictures(image_blocks, gradients + images)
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
            line["bbox"] = rect_coords(bounds)


    def _preprocess_text(self, **settings):
        """Select visible text or the existing invisible layer, span by span."""
        raw = self.page_engine.get_text(
            "rawdict",
            flags=fitz.TEXT_MEDIABOX_CLIP | fitz.TEXT_CID_FOR_UNKNOWN_UNICODE,
            sort=settings.get("sort", False),
        )
        hidden = settings["ocr"] == 2
        measure = (not hidden and settings.get("text_scale", 1.0) == 1.0
                   and not getattr(self.page_engine, "rotation", 0))
        blocks = []
        for block in raw.get("blocks", []):
            lines = []
            for line in block["lines"]:
                # PyMuPDF exposes opacity on each span. In particular, an
                # invisible OCR run and painted text can have identical boxes.
                # Clipping-only copies do not represent OCR content.
                spans = [
                    span for span in line["spans"]
                    if (span["alpha"] == 0) == hidden
                    and not (hidden and span["char_flags"] & fitz.mupdf.FZ_STEXT_CLIPPED)
                ]
                if not spans:
                    continue
                if len(spans) != len(line["spans"]):
                    line["spans"] = spans
                    line["bbox"] = bounds(spans)
                if "dir" in line:
                    line["dir"] = snap_direction(line["dir"])
                self._repair_type3_bounds(line)
                if measure and line.get("dir") == (1, 0) and not line.get("wmode"):
                    for span in spans:
                        spacing = _condensed_spacing(span)
                        if spacing:
                            span["char_spacing"] = spacing
                lines.append(line)
            if lines:
                block["lines"] = lines
                blocks.append(block)
        recover_glyphs(self.page_engine, blocks, settings.get("_glyph_names"))
        if settings.get("_scaled_fonts"):
            repair_scaled_text(blocks, settings["_scaled_fonts"])
        for block in blocks:
            block["lines"] = logical_lines(block["lines"])
            block["bbox"] = bounds(block["lines"])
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
            if link["kind"] in (fitz.LINK_GOTO, fitz.LINK_NAMED):
                target = link.get("page")
                if type(target) is not int or target < 0:
                    continue
                destination = {"target_page": target}
            elif link["kind"] == fitz.LINK_URI:
                uri = link.get("uri")
                if not valid_link_uri(uri):
                    # Never rewrite a malformed destination. Keep its visible text.
                    continue
                destination = {"uri": uri}
            else:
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
                **destination,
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
            covered = 0.0
            left = strip.x0
            for rect in links:
                if cls._underline_overlap(strip, rect):
                    right = min(rect.x1, strip.x1)
                    covered += max(0, right - max(left, rect.x0))
                    left = max(left, right)
            if not covered or covered < strip.width * 0.7:
                result.append(picture)
        return result
