"""Restore a complete set of page layouts without changing live state on failure."""

from sys import float_info

from ..errors import checkpoint
from .Page import Page


def _dimension(value):
    return type(value) in (int, float) and 0 <= value <= float_info.max


def _page(raw, index):
    for key in ("width", "height"):
        if not _dimension(raw.get(key)) or not raw[key]:
            raise ValueError(f"Invalid {key} on layout page {index}")
    margin = raw.get("margin", (0,) * 4)
    if not isinstance(margin, (list, tuple)) or len(margin) != 4 or not all(map(_dimension, margin)):
        raise ValueError(f"Invalid margin on layout page {index}")
    for key in ("sections", "floats", "margin_labels"):
        if not isinstance(raw.get(key, []), list):
            raise ValueError(f"Invalid {key} on layout page {index}")
    if "line_number_start" in raw:
        first = raw["line_number_start"]
        if type(first) is not int or not 1 <= first <= 32768:
            raise ValueError(f"Invalid line_number_start on layout page {index}")
    running = raw.get("running", {})
    rules = raw.get("running_rules", {})
    if (not isinstance(running, dict) or not isinstance(rules, dict)
            or not rules.keys() <= running.keys() <= {"header", "footer"}
            or any(not isinstance(row, list) or not 1 <= len(row) <= 3 for row in running.values())):
        raise ValueError(f"Invalid running text on layout page {index}")
    for rule in rules.values():
        if (not isinstance(rule, dict) or not isinstance(rule.get("above"), bool)
                or type(rule.get("color")) is not int or not 0 <= rule["color"] <= 0xFFFFFF
                or not all(_dimension(rule.get(k)) for k in ("width", "gap", "left", "right"))):
            raise ValueError(f"Invalid running text separator on layout page {index}")
    try:
        return Page().restore(raw)
    except (AttributeError, KeyError, IndexError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"Invalid layout for page {index}") from exc


def restore_layout(parts, count, *, previous=(), selected=None):
    """Validate indexes across all snapshots before publishing any pages.

    Size the result from the open PDF, never an allocation count in JSON.
    Read worker files one at a time and retain only the restored page objects.
    """
    if previous and len(previous) != count:
        raise ValueError("PDF page count changed. Clear or replace the existing layout before merging.")
    restored = {}

    def check_index(index):
        if type(index) is not int or not 0 <= index < count:
            raise ValueError(f"Invalid layout page index {index!r} for {count} pages")
        if index in restored:
            raise ValueError(f"Duplicate layout page index {index}")

    empty = True
    for data in parts:
        checkpoint()
        if not isinstance(data, dict) or not isinstance(data.get("pages"), list):
            raise ValueError("Expected a layout with a pages list")
        skipped = data.get("skipped", [])
        if not isinstance(skipped, list):
            raise ValueError("Expected a list of skipped page indexes")
        num = data.get("page_cnt", count)
        if type(num) is int and num == 0 and not data["pages"] and not skipped:
            # A snapshot taken before load_pages().
            continue
        if type(num) is not int or num != count:
            raise ValueError(f"Layout page_cnt must match the PDF ({count} pages)")
        empty = False
        for index in skipped:
            check_index(index)
            page = Page(id=index)
            page.failed = True
            restored[index] = page
        for raw in data["pages"]:
            checkpoint()
            if not isinstance(raw, dict):
                raise ValueError("Each layout page must be an object")
            index = raw.get("id")
            check_index(index)
            restored[index] = _page(raw, index)

    if selected is not None and restored.keys() != set(selected):
        raise ValueError("Worker layouts do not match the selected pages")
    if empty and not previous:
        return []
    pages = []
    for i in range(count):
        if i in restored:
            pages.append(restored[i])
        else:
            pages.append(previous[i] if previous else Page(id=i))
    return pages
