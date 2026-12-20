"""Shared validation for conversion, table extraction and the individual layout steps."""

from collections.abc import Mapping
from math import isfinite
from os import fspath
import re
import warnings

from .image.ImageSettings import ImageSettings

_UNIT_INTERVAL = {
    "line_overlap_threshold",
    "line_break_width_ratio",
    "line_break_free_space_ratio",
    "page_margin_factor_top",
    "page_margin_factor_bottom",
}
_POSITIVE = {"clip_image_res_ratio", "max_line_spacing_ratio"}
_DEFAULT_IMAGES = ImageSettings()


# Internal layout thresholds and the old diagnostic flag. Honor previously
# saved keyword dictionaries without exposing these as public defaults.
_LEGACY = {
    "debug": False,
    "min_section_height": 20.0,
    "connected_border_tolerance": 0.5,
    "max_border_width": 6.0,
    "min_border_clearance": 2.0,
    "float_image_ignorable_gap": 5.0,
    "shape_min_dimension": 2.0,
    "max_line_spacing_ratio": 1.5,
    "line_overlap_threshold": 0.9,
    "line_break_width_ratio": 0.5,
    "line_break_free_space_ratio": 0.1,
    "line_separate_threshold": 5.0,
    "new_paragraph_free_space_ratio": 0.85,
    "lines_left_aligned_threshold": 1.0,
    "lines_right_aligned_threshold": 1.0,
    "lines_center_aligned_threshold": 2.0,
    "min_svg_gap_dx": 15.0,
    "min_svg_gap_dy": 2.0,
    "min_svg_w": 2.0,
    "min_svg_h": 2.0,
}


def default_settings() -> dict:
    """Return fresh public defaults, including an independent font map."""
    return {
        "ocr": 0,
        "ocr_language": "eng",
        "ocr_dpi": 240,
        "tessdata": None,
        "sort": False,
        "headers_footers": "off",
        "line_numbers": "off",
        "page_bookmarks": False,
        "heading_styles": "off",
        "ignore_page_error": False,
        "multi_processing": False,
        "cpu_count": 0,
        "font_substitutions": {},
        "text_scale": 1.0,
        "page_margin_factor_top": 0.5,
        "page_margin_factor_bottom": 0.5,
        "ignore_images": False,
        **vars(_DEFAULT_IMAGES),
        "clip_image_res_ratio": 4.0,
        "tables_only": False,
        "join_tables": False,
        "extract_stream_table": False,
        "rasterize_equations": False,
        "rasterize_bar_charts": True,
        "parse_lattice_table": True,
        "parse_stream_table": True,
        "delete_end_line_hyphen": False,
        "raw_exceptions": False,
        "list_not_table": True,
    }


def layout_settings(settings: dict) -> dict:
    """Supply internal defaults for direct page calls using public options."""
    if "_image_settings" in settings:
        return settings
    return {**_LEGACY, **settings, "_image_settings": ImageSettings.from_settings(settings)}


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


def conversion_settings(defaults: dict, overrides: dict, method="convert", supported=None) -> dict:
    """Return a fresh settings mapping or fail before parsing a page."""
    unknown = overrides.keys() - defaults.keys() - _LEGACY.keys()
    if unknown:
        raise TypeError(f"Unknown conversion settings: {', '.join(sorted(unknown))}")
    settings = layout_settings(defaults | overrides)
    changed = set()
    for name, value in overrides.items():
        default = defaults[name] if name in defaults else _LEGACY[name]
        if isinstance(default, bool):
            if not isinstance(value, bool):
                raise TypeError(f"{name} must be a boolean")
        elif name in ("headers_footers", "line_numbers"):
            if not isinstance(value, str) or value not in ("off", "word", "remove"):
                raise ValueError(f"{name} must be 'off', 'word' or 'remove'")
        elif name == "heading_styles":
            if not isinstance(value, str) or value not in ("off", "outline"):
                raise ValueError("heading_styles must be 'off' or 'outline'")
        elif name == "font_substitutions":
            settings[name] = _font_substitutions(value)
        elif name == "cpu_count":
            if type(value) is not int or value < 0:
                raise ValueError("cpu_count must be a non-negative integer")
        elif name == "ocr":
            if type(value) is not int or value not in (0, 1, 2):
                raise ValueError("ocr must be 0 (visible text), 1 (recognize scans) "
                                 "or 2 (existing hidden text)")
        elif name == "ocr_language":
            if not isinstance(value, str) or not re.fullmatch(
                r"(?:script/)?[a-zA-Z0-9_-]+(?:\+(?:script/)?[a-zA-Z0-9_-]+)*", value
            ):
                raise ValueError("ocr_language must name one or more languages, e.g. 'eng+spa'")
        elif name == "ocr_dpi":
            if type(value) is not int or not 1 <= value <= 1200:
                raise ValueError("ocr_dpi must be an integer between 1 and 1200")
        elif name == "tessdata" and value is not None:
            try:
                value = fspath(value)
            except TypeError as error:
                raise TypeError("tessdata must be a folder path") from error
            if not isinstance(value, str) or not value.strip() or "\0" in value:
                raise ValueError("tessdata must be a nonempty folder path")
            settings[name] = value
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
        if settings[name] != default:
            changed.add(name)

    if method == "convert_batched" and (settings["multi_processing"] or settings["cpu_count"] or settings["debug"]):
        raise ValueError("Batched conversion does not support multiprocessing or debug mode")
    debug = method == "debug_page" or (method == "convert" and settings["debug"])
    if debug and settings["multi_processing"]:
        raise ValueError("Debug mode cannot run with multiprocessing")

    # Old callers often unpack the entire dictionary. Warn only for changes.
    notices = []
    legacy = changed.intersection(_LEGACY)
    if legacy:
        notices.append(f"Deprecated conversion settings: {', '.join(sorted(legacy))}.")
    if supported is not None:
        ignored = changed - legacy - supported.__optional_keys__
        if ignored:
            notices.append(f"{method}() ignores {', '.join(sorted(ignored))}.")
    if notices:
        warnings.warn(" ".join(notices), DeprecationWarning, stacklevel=3)
    return settings
