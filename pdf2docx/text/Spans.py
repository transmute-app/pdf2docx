# -*- coding: utf-8 -*-

'''A group of TextSpan and ImageSpan objects.
'''

from unicodedata import bidirectional

from ..common.Collection import ElementCollection
from .Char import Char
from .TextSpan import TextSpan
from ..image.ImageSpan import ImageSpan

class Spans(ElementCollection[TextSpan | ImageSpan]):
    '''Collection of TextSpan and ImageSpan instances.'''

    def restore(self, raws:list):
        """Recreate spans, retaining word separators split off by the PDF producer."""
        spans = [ImageSpan(raw) if "image" in raw else TextSpan(raw) for raw in raws]
        # Stored layouts have already resolved spacing and split spans at
        # style boundaries. A second cleanup can drop intentional word gaps.
        if all("image" in raw or ("text" in raw and "chars" not in raw) for raw in raws):
            self.extend(spans)
            return self
        if getattr(self.parent, "dir", [1, 0]) == [1, 0] and any(
            isinstance(span, TextSpan) and "\u200b" in span.text for span in spans
        ):
            self._restore_spaces(spans)

        # Keep an interior blank between words, including across a change of font.
        # Empty margins and duplicated spacing should not affect line bounds.
        pending = None
        previous = ""
        for span in spans:
            if isinstance(span, ImageSpan):
                previous = ""
                pending = None
                self.append(span)
                continue
            text = span.text
            if not text.strip() and not span.style:
                if text and previous and not previous[-1].isspace() and pending is None:
                    pending = span
                continue
            if pending is not None and text and not text[0].isspace():
                self.append(pending)
            pending = None
            self.append(span)
            previous = text
        return self

    @staticmethod
    def _restore_spaces(spans):
        """Skia can mark *both* visible spaces and unadvanced glyphs as U+200B.

        Only consider space-sized glyphs. A genuine zero-width break must remain
        available to Word, and other ActualText replacements must stay intact.
        """
        previous: Char | None = None
        marker: Char | None = None
        threshold = 0.0
        for span in spans:
            if not isinstance(span, TextSpan) or not span.chars:
                previous = marker = None
                continue
            for char in span.chars:
                if char.c == "\u200b" and char.bbox.width > 0.1 * span.size and char.origin:
                    if marker is None:
                        marker = char
                        threshold = 0.1 * span.size
                    char.c = ""
                    continue
                if (marker is not None and marker.origin and char.origin and previous is not None
                        and not previous.c.isspace() and not char.c.isspace()):
                    # RTL origins are on the left edge of each glyph. A jump
                    # to the left includes the width of the following letter.
                    advance = char.origin[0] - marker.origin[0]
                    if advance < 0 and any(bidirectional(c) in ("R", "AL") for c in previous.c + char.c):
                        advance = previous.bbox.x0 - char.bbox.x1
                    if advance > threshold:
                        marker.c = " "
                previous = char
                marker = None
        for span in spans:
            if isinstance(span, TextSpan) and span.chars:
                span.chars = [char for char in span.chars if char.c]
                if span.chars:
                    span.update_bbox(span.cal_bbox())

    @property
    def text_spans(self):
        '''Get TextSpan instances.'''
        spans = list(filter(
            lambda span: isinstance(span, TextSpan), self._instances
        ))
        return Spans(spans)

    @property
    def image_spans(self):
        '''Get ImageSpan instances.'''
        spans = list(filter(
            lambda span: isinstance(span, ImageSpan), self._instances
        ))
        return Spans(spans)


    def strip(self):
        '''Remove redundant blanks at the begin/end span.'''
        stripped = False
        if not self._instances: return stripped
        
        # left strip the first span
        left_span = self._instances[0]
        if isinstance(left_span, TextSpan): stripped = left_span.lstrip()

        # right strip the last span
        right_span = self._instances[-1]
        if isinstance(right_span, TextSpan): stripped = right_span.rstrip() or stripped

        # update bbox
        if stripped: self._parent.update_bbox(self.bbox)

        return stripped
