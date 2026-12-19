"""Normalize public page selections before parsing any layouts."""

from operator import index


def _page_number(value, name, zero_based):
    if isinstance(value, bool):
        raise TypeError(f"{name} must be an integer")
    try:
        number = index(value)
    except TypeError:
        raise TypeError(f"{name} must be an integer") from None
    if zero_based or number < 0:
        return number
    if number == 0:
        raise ValueError(f"{name} cannot be zero with one-based page numbering")
    return number - 1


def selection(start, end, pages, zero_based=True):
    """Return zero-based arguments, preserving negative offsets and exclusive ends."""
    if not isinstance(zero_based, bool):
        raise TypeError("zero_based_index must be a boolean")
    if pages is not None:
        if isinstance(pages, (str, bytes, bytearray)):
            raise TypeError("pages must be an integer or an iterable of integers")
        try:
            items = iter(pages)
        except TypeError:
            items = (pages,)
        return 0, None, [_page_number(item, "page", zero_based) for item in items]
    first = 0 if start is None else _page_number(start, "start", zero_based)
    stop = None if end is None else _page_number(end, "end", zero_based)
    return first, stop, None


def page_indexes(start, end, pages, count):
    """Resolve explicit indexes once in document order. Keep ranges lazy."""
    first, stop, selected = selection(start, end, pages)
    all_pages = range(count)
    if selected is None:
        return all_pages[first:stop]
    for number in selected:
        if not -count <= number < count:
            raise IndexError(f"Page index {number} out of range for {count} pages")
    return sorted({all_pages[number] for number in selected})
