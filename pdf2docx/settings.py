"""Shared validation for conversion, table extraction and the individual layout steps."""

from collections.abc import Mapping
from math import isfinite

from .image.ImageSettings import ImageSettings

_UNIT_INTERVAL = {
    "line_overlap_threshold",
    "line_break_width_ratio",
    "line_break_free_space_ratio",
    "page_margin_factor_top",
    "page_margin_factor_bottom",
}
_POSITIVE = {"clip_image_res_ratio", "max_line_spacing_ratio"}
_DEBUG_INTERNALS = {"debug_doc"}


def _font_substitutions(value):
    """Normalize the lookup once and give workers a plain, independent dict."""
    if not isinstance(value, Mapping):
        raise TypeError("font_substitutions must map PDF fonts to Word font names")
    result = {}
    for original, target in value.items():
        for name in (original, target):
            if not isinstance(name, str):
                raise TypeError("font_substitutions must contain only string names")
            if not name.strip() or not name.isprintable():
                raise ValueError("font_substitutions requires nonempty, printable names")
        key = original.strip().casefold()
        if key in result:
            raise ValueError(f"Duplicate font_substitutions entry for {original!r}")
        result[key] = target.strip()
    return result


def conversion_settings(defaults: dict, overrides: dict) -> dict:
    """Return a fresh settings mapping or fail before parsing a page."""
    unknown = overrides.keys() - defaults.keys() - _DEBUG_INTERNALS
    if unknown:
        raise TypeError(f"Unknown conversion settings: {', '.join(sorted(unknown))}")
    settings = {**defaults, **overrides}
    for name, default in defaults.items():
        value = settings[name]
        if isinstance(default, bool):
            if not isinstance(value, bool):
                raise TypeError(f"{name} must be a boolean")
        elif name == "headers_footers":
            if not isinstance(value, str) or value not in ("off", "word", "remove"):
                raise ValueError("headers_footers must be 'off', 'word' or 'remove'")
        elif name == "heading_styles":
            if not isinstance(value, str) or value not in ("off", "outline"):
                raise ValueError("heading_styles must be 'off' or 'outline'")
        elif name == "font_substitutions":
            settings[name] = _font_substitutions(value)
        elif name == "cpu_count":
            if type(value) is not int or value < 0:
                raise ValueError("cpu_count must be a non-negative integer")
        elif name == "ocr":
            if type(value) is not int or value not in (0, 2):
                raise ValueError(
                    "ocr must be 0 (visible text) or 2 (existing hidden text). "
                    "This converter does not perform OCR."
                )
        elif isinstance(default, float):
            if isinstance(value, bool) or not isinstance(value, (float, int)):
                raise TypeError(f"{name} must be a number")
            if not isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and non-negative")
            if name == "text_scale" and not 0.01 <= value <= 6:
                raise ValueError("text_scale must be between 0.01 and 6")
            if name in _UNIT_INTERVAL and value > 1:
                raise ValueError(f"{name} must be between 0 and 1")
            if name in _POSITIVE and not value:
                raise ValueError(f"{name} must be positive")
    ImageSettings.from_settings(settings)
    return settings
