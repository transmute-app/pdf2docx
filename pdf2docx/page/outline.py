"""Match PDF outline entries to printed headings on their destination page."""

from collections import defaultdict
import re
from unicodedata import normalize

from ..text.Line import Line


_PREFIX = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*|[IVXLCDM]+(?:-[A-Z])?|[A-Z])(?:[.)\-:]?\s+|[.)])"
)


def outline_by_page(pdf, mode):
    """Read the outline once, including when rendering multiple page batches."""
    pages: defaultdict[int, list[tuple[int, str]]] = defaultdict(list)
    if mode == "off":
        return pages
    for level, label, number in pdf.get_toc():
        if number > 0 and level > 0 and label.strip():
            pages[number - 1].append((min(9, level), label))
    return pages


def _key(text):
    return "".join(c for c in normalize("NFKC", text).casefold() if c.isalnum())


def _keys(text):
    # A printed section number may be absent from the corresponding bookmark.
    full = _key(text)
    short = _key(_PREFIX.sub("", text))
    if short and short != full:
        return full, short
    return (full,) if full else ()


def _rows(column):
    rows = column.blocks.group_by_physical_rows(sorted=True)
    for row in rows:
        row.sort_in_line_order()
        if any(not line.is_horizontal_text or line.image_spans
               or line.tab_leader for line in row):
            yield None
            continue
        label = " ".join(line.raw_text for line in row)
        if not label.strip():
            yield None
            continue
        size = max(span.size for line in row for span in line.spans)
        yield row, label, size


def _candidates(page):
    for section in page.sections:
        for column in section:
            rows = list(_rows(column))
            for i, first in enumerate(rows):
                if first is None:
                    continue
                lines: list[Line] = []
                text = ""
                # Long outline titles can wrap over several lines of a narrow column.
                for candidate in rows[i:i+6]:
                    if candidate is None:
                        break
                    row, label, size = candidate
                    if lines and (row.bbox.y0 - lines[-1].bbox.y1 > first[2] or
                                  abs(size - first[2]) > 0.2 * first[2]):
                        break
                    text = f"{text} {label}".strip()
                    lines.extend(row)
                    yield text, first[2], tuple(lines)


def mark_headings(page, entries):
    """Prefer exact matches, then larger print. Never add missing title text."""
    wanted = {key for _, title in entries for key in _keys(title)}
    candidates = defaultdict(list)
    for text, size, lines in _candidates(page):
        for key in _keys(text):
            if key in wanted:
                candidates[key].append((_key(text), size, lines))
    for index, (level, title) in enumerate(entries):
        matches = [item for key in _keys(title) for item in candidates.get(key, ())
                   if not any(line.heading for line in item[2])]
        if not matches:
            continue
        _, _, lines = max(matches, key=lambda item: (item[0] == _key(title), item[1]))
        for line in lines:
            line.heading = (index, level)
