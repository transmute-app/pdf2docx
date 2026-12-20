'''Extract fonts properties from PDF.

Font properties like font name, size are covered in :py:class:`~pdf2docx.text.TextSpan`,
but more generic properties are required further:

* Font family name. The font name extracted and set in ``TextSpan`` might not valid when
  directly used in MS Word, e.g. "ArialMT" should be "Arial". So, we need to get font
  family name, which should be accepted by MS Word, based on the font file itself.

* Font line height ratio. As line height = font_size * line_height_ratio, it's used to
  calculate relative line spacing. In general, 1.12 is an approximate value to this ratio,
  but it's in fact a font-related value, especially for CJK font.

    * So, extract font metrics, e.g. ascender and descender, with third party library ``fontTools``
      in first priority. This can obtain an accurate line height ratio, but sometimes the
      embedded font data might crash.

    * Then, we have to use the default properties, i.e. ascender and descender, extracted by
      ``PyMuPDF`` directly, but this value isn't so accurate.
'''

import os
import re
from functools import cached_property
from io import BytesIO
from collections import namedtuple
from fontTools.cffLib import CFFFontSet  # type: ignore[import-untyped]
from fontTools.ttLib import TTFont  # type: ignore[import-untyped]
from .glyphs import Glyph
from .scaled import ScaledFont, scaled_font
from ..common.Collection import BaseCollection
from ..common.constants import (CJK_CODEPAGE_BITS, CJK_UNICODE_RANGE_BITS, CJK_UNICODE_RANGES)
from ..common.share import decode
from ..errors import checkpoint


Font = namedtuple('Font', [ 'descriptor',     # font descriptor
                            'name',           # real font name
                            'line_height'])   # standard line height ratio


class Fonts(BaseCollection):
    '''Extracted fonts properties from PDF.'''

    @cached_property
    def scaled_fonts(self) -> dict[str, ScaledFont]:
        return {}

    @cached_property
    def glyph_names(self) -> dict[tuple[int, int], Glyph]:
        """Share recovered characters across batches without retaining font data."""
        return {}

    def get(self, font_name:str):
        '''Get matched font by font name, or return None.'''
        target = self._to_descriptor(font_name)

        # 1st priority: check right the name
        for font in self:
            if target==font.descriptor: return font

        # 2nd priority: target name is contained in font name
        for font in self:
            if target in font.descriptor: return font

        # 3rd priority: target name contains font name
        for font in self:
            if font.descriptor in target: return font

        return None


    @classmethod
    def extract(cls, fitz_doc, indexes=None):
        '''Extract fonts from PDF and get properties.
        * Only embedded fonts (v.s. the base 14 fonts) can be extracted.
        * The extracted fonts may be invalid due to reason from PDF file itself.
        '''
        # Only inspect pages that contribute to the document. Keep font
        # order deterministic when different subsets share a family name.
        if indexes is None:
            indexes = range(len(fitz_doc))
        xrefs: set[int] = set()
        for index in indexes:
            checkpoint()
            xrefs.update(font[0] for font in fitz_doc[index].get_fonts())

        fonts = []
        measures: dict[str, ScaledFont | None] = {}
        for xref in sorted(xrefs):
            checkpoint()
            basename, ext, _, buffer = fitz_doc.extract_font(xref)
            if not basename: continue

            basename = decode(basename)
            name = cls._normalized_font_name(basename)
            descriptor = cls._to_descriptor(name)

            line_height = None
            scaled = None
            # Base fonts and bare CFF streams have no OpenType tables.
            if buffer and ext in ("pfa", "pfb"):
                # Keep the PostScript descriptor for matching PDF spans.
                # Expose the actual family for Word's font substitution.
                name = cls._type1_family(buffer) or name
            elif buffer and ext != "n/a":
                try:
                    if ext == "cff":
                        name = cls._cff_family(buffer, name) or name
                    else:
                        with TTFont(BytesIO(buffer)) as tt:
                            name = cls.get_font_family_name(tt) or name
                            descriptor = cls._to_descriptor(name)
                            line_height = cls.get_line_height_factor(tt)
                            scaled = scaled_font(tt)
                            if scaled:
                                descriptor = cls._to_descriptor(cls._normalized_font_name(basename))
                                line_height /= scaled.scale
                except MemoryError:
                    raise
                except Exception:
                    # Malformed font tables are common in subsetted fonts.
                    # Preserve the PDF-provided name and use measured spacing.
                    line_height = None

            # Conflicting subsets cannot be identified from a span name.
            for face in (basename.split("+")[-1], name):
                if measures.setdefault(face, scaled) != scaled:
                    measures[face] = None
            fonts.append(Font(
                descriptor=descriptor,
                name=name,
                line_height=line_height))

        result = cls(fonts)
        result.scaled_fonts.update((k, v) for k, v in measures.items() if v is not None)
        return result


    @staticmethod
    def _cff_family(data, name):
        """Read a bare CFF name dictionary, preserving the PDF face for matching."""
        # Keep portable base names when the embedded data is a substitute.
        if name in ("Helvetica", "Times", "Courier", "Symbol", "ZapfDingbats"):
            return ""
        fonts = CFFFontSet()
        fonts.decompile(BytesIO(data), None)
        if len(fonts) != 1:
            return ""
        top = fonts[0]
        family = getattr(top, "FamilyName", "").strip()
        full = getattr(top, "FullName", "").strip()
        # Separate math alphabets can have the same FamilyName. Require a
        # matching full name before using that family for editable Word text.
        if (0 < len(family) <= 127 and family.isprintable()
                and (full == family or full.startswith(family + " "))):
            return family
        return ""


    @staticmethod
    def _type1_family(data):
        """Read a plain FamilyName declaration without executing PostScript."""
        header = data[:16384].partition(b"eexec")[0]
        # Custom glyph encodings can share one family across distinct
        # math symbol and text faces. Retain those specialized face names.
        if re.search(rb"/Encoding\s+\d+\s+array\b", header):
            return ""
        match = re.search(
            rb"(?m)^[ \t]*/FamilyName[ \t]*\(([^()\\\r\n]{1,127})\)[ \t]+(?:readonly[ \t]+)?def\b",
            header.replace(b"\r", b"\n"),
        )
        if match:
            value = match[1].strip()
            if value.isascii():
                name = value.decode("ascii")
                if name.isprintable():
                    return name
        return ""


    @staticmethod
    def _normalized_font_name(name):
        '''Normalize raw font name, e.g. BCDGEE+Calibri-Bold, BCDGEE+Calibri -> Calibri.'''
        return name.split('+')[-1].split('-')[0]


    @staticmethod
    def _to_descriptor(name:str):
        '''Remove potential space, dash in font name, and turn to upper case.'''
        return name.replace(' ', '').replace('-', '').upper()


    @staticmethod
    def get_font_family_name(tt_font:TTFont):
        '''Get the font family name from the font's names table.

        https://gist.github.com/pklaus/dce37521579513c574d0
        '''
        # Use each name record's declared encoding. UTF-16 names need
        # not contain a NUL byte, particularly for Japanese and Chinese.
        family = tt_font["name"].getDebugName(1) if "name" in tt_font else ""
        return Fonts._normalized_font_name(family or "")


    @staticmethod
    def get_line_height_factor(tt_font:TTFont):
        '''Calculate line height ratio based on ``hhea`` and ``OS/2`` tables.

        Fon non-CJK fonts::

            f = (hhea.Ascent - hhea.Descent + hhea.LineGap) / units_per_em

        For non-CJK fonts (Windows)::

            f = (OS/2.winAscent + OS/2.winDescent + [External Leading]) / units_per_em
            External Leading = MAX(0, hhea.LineGap - ((OS/2.WinAscent + OS/2.winDescent) - (hhea.Ascent - hhea.Descent)))

        For CJK fonts::

            f = 1.3 * (hhea.Ascent - hhea.Descent) / units_per_em

        Read more:
        * https://docs.microsoft.com/en-us/typography/opentype/spec/recom#baseline-to-baseline-distances
        * https://github.com/source-foundry/font-line#baseline-to-baseline-distance-calculations
        * https://www.zhihu.com/question/23349103
        * https://github.com/source-foundry/font-line/blob/master/lib/fontline/metrics.py
        '''
        units_per_em = tt_font["head"].unitsPerEm

        # hhea metrics
        hhea = tt_font["hhea"]
        hhea_ascent = hhea.ascent
        hhea_descent = hhea.descent
        hhea_linegap = hhea.lineGap

        hhea_total_height = hhea_ascent + abs(hhea_descent)
        hhea_btb_distance =  hhea_total_height + hhea_linegap

        # depends on System
        if os.name=='nt' and "OS/2" in tt_font:

            # OS/2 metrics
            os2 = tt_font["OS/2"]
            os2_win_ascent = os2.usWinAscent
            os2_win_descent = os2.usWinDescent
            os2_win_total_height = os2_win_ascent + os2_win_descent
            win_external_leading = max(0.0, hhea_linegap-(os2_win_total_height-hhea_total_height))
            win_btb_distance = os2_win_total_height + win_external_leading

            btb_distance = win_btb_distance

        else:
            btb_distance = hhea_btb_distance

        # depends on CJK font or not
        cjk = Fonts.is_cjk_font(tt_font)
        distance = 1.3*hhea_total_height if cjk else 1.0*btb_distance

        return distance / units_per_em


    @staticmethod
    def is_cjk_font(tt_font:TTFont):
        '''Test font object to confirm that it meets our definition of a CJK font file.

        The definition is met if any of the following conditions are True:
        1. The font has a CJK code page bit set in the OS/2 table
        2. The font has a CJK Unicode range bit set in the OS/2 table
        3. The font has any CJK Unicode code points defined in the cmap table

        https://github.com/googlefonts/fontbakery/blob/main/Lib/fontbakery/profiles/shared_conditions.py
        '''
        if "OS/2" in tt_font:
            os2 = tt_font["OS/2"]
            code_pages = getattr(os2, "ulCodePageRange1", 0)
            if any(code_pages & (1 << bit) for bit in CJK_CODEPAGE_BITS.values()):
                return True
            for bit in CJK_UNICODE_RANGE_BITS.values():
                field, offset = divmod(bit, 32)
                ranges = getattr(os2, f"ulUnicodeRange{field + 1}", 0)
                if ranges & (1 << offset):
                    return True

        try:
            cmap = tt_font.getBestCmap()
        except MemoryError:
            raise
        except Exception:
            return False
        if not cmap:
            return False

        # Subsetted PDF fonts typically have fewer glyphs than the number
        # of Unicode code points in the CJK blocks.
        return any(
            lo <= codepoint <= hi
            for codepoint in cmap
            for lo, hi in CJK_UNICODE_RANGES
        )
