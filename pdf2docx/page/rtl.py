"""Keep horizontal Arabic and Hebrew text in logical order during PDF import."""

from itertools import chain
from unicodedata import bidirectional, normalize

from .contents import bounds


def _direction(char):
    value = char["c"]
    return bidirectional(value) if len(value) == 1 else ""


def _logical_span(span):
    """Repair misplaced punctuation and numbers in an otherwise RTL run.

    MuPDF can extract a final period first, or append the leading number
    after the words. Keep each base and its marks together and treat dates
    and decimal numbers as units. Never reverse the individual code points.
    """
    chars = span.get("chars", ())
    if not any(not c["c"].isascii() and _direction(c) in ("R", "AL") for c in chars):
        return False
    directions = [_direction(c) for c in chars]
    for char in chars:
        # Older MuPDF builds expose the contextual Arabic presentation forms.
        # Only decompose these forms, leaving other compatibility characters alone.
        c = char["c"]
        if "\ufb50" <= c <= "\ufdff" or "\ufe70" <= c <= "\ufefc":
            value = normalize("NFKC", c)
            char["c"] = value.lstrip() if value[:1] == " " and len(value) > 1 else value
    if any(d in ("L", "LRE", "RLE", "LRO", "RLO", "LRI", "RLI", "FSI") for d in directions):
        return True
    if len(chars) < 2 or not all(c.get("origin") for c in chars):
        return True

    # A significant jump to the right distinguishes a misplaced fragment
    # from small offsets used for shaping or kerning.
    groups = []
    prev_numeric = False
    digits = ("EN", "AN")
    for i, (char, direction) in enumerate(zip(chars, directions)):
        numeric = direction in digits or (
            direction in ("CS", "ES") and i and i + 1 < len(chars)
            and directions[i-1] in digits and directions[i+1] in digits
        )
        if groups and (direction in ("NSM", "BN") or (numeric and prev_numeric)):
            groups[-1].append(char)
        else:
            groups.append([char])
        prev_numeric = numeric

    def position(group):
        return group[0]["origin"][0]

    threshold = span["size"] * 0.3
    if any(position(b) - position(a) > threshold for a, b in zip(groups, groups[1:])):
        groups.sort(key=position, reverse=True)
        span["chars"] = list(chain.from_iterable(groups))
        span["origin"] = span["chars"][0]["origin"]
    return True


def _touching(previous, current):
    """Check neighboring fragments on a shared baseline, within one PDF block."""
    if any(tuple(line.get("dir", ())) != (1, 0) or line.get("wmode") for line in (previous, current)):
        return False
    last, first = previous["spans"][-1], current["spans"][0]
    if not last.get("origin") or not first.get("origin"):
        return False
    size = min(last["size"], first["size"])
    gap = previous["bbox"][0] - current["bbox"][2]
    return abs(gap) <= 0.15 * size and abs(last["origin"][1] - first["origin"][1]) <= 0.08 * size


def logical_lines(lines):
    """Rejoin adjacent RTL fragments before layout sorts rows left to right."""
    result = []
    previous_rtl = False
    for line in lines:
        rtl = False
        if tuple(line.get("dir", ())) == (1, 0) and not line.get("wmode"):
            for span in line["spans"]:
                rtl |= _logical_span(span)
        if result and (rtl or previous_rtl) and _touching(result[-1], line):
            previous = result[-1]
            previous["spans"].extend(line["spans"])
            previous["bbox"] = bounds((previous, line))
            previous_rtl = True
        else:
            result.append(line)
            previous_rtl = rtl
    return result
