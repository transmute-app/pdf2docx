"""Keep horizontal Arabic and Hebrew text in logical order during PDF import."""

from itertools import chain, pairwise
import re
from unicodedata import bidirectional, normalize

from .contents import bounds, glyph_runs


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
    directions = [_direction(c) for c in chars]
    if "R" not in directions and "AL" not in directions:
        return False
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
    groups: list[list[dict]] = []
    prev_numeric = False
    digits = ("EN", "AN")
    for i, (char, direction) in enumerate(zip(chars, directions)):
        numeric = direction in digits or (
            direction in ("CS", "ES") and i > 0 and i + 1 < len(chars)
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


_INDIC_DIGITS = r"[\u0660-\u0669\u06f0-\u06f9]+"
_NUMBER = re.compile(rf"{_INDIC_DIGITS}(?:[.,:/،٫٬]{_INDIC_DIGITS})*")


def _order_numbers(line, rtl):
    """Recover left-to-right Arabic-Indic numbers from reverse PDF glyph order."""
    spans = line["spans"]
    if not any("\u0660" <= c["c"] <= "\u0669" or "\u06f0" <= c["c"] <= "\u06f9"
               for span in spans for c in span.get("chars", ())):
        return

    if any(not c.get("origin") for span in spans for c in span["chars"]):
        return

    # Older MuPDF versions sometimes add a second, synthetic space that
    # covers the entire following number alongside a real separator.
    for span in spans:
        chars = span["chars"]
        if (len(chars) == 2 and chars[0]["c"] == chars[1]["c"] == " "
                and not chars[0].get("synthetic") and chars[1].get("synthetic")):
            span["chars"] = chars[:1]
            span["bbox"] = chars[0]["bbox"]

    # Some extractors list the trailing word, a space and the number in
    # visual left-to-right order. Only reverse a wholly disjoint RTL row.
    if (rtl and len(spans) > 1
            and all(span.get("origin") for span in spans)
            and all(-0.5 <= right["bbox"][0] - left["bbox"][2] <= 0.5 * left["size"]
                    and abs(left["origin"][1] - right["origin"][1]) <= 0.1 * left["size"]
                    for left, right in pairwise(spans))
            and not any(_direction(c) == "L" for span in spans for c in span["chars"])):
        spans.reverse()

    pairs = [(span, c) for span in spans for c in span["chars"]]
    # Exactly one character per index, including expanded Arabic ligatures.
    text = "".join(c["c"] if len(c["c"]) == 1 else " " for _, c in pairs)
    changed = False
    for match in _NUMBER.finditer(text):
        start, end = match.span()
        if end - start < 2:
            continue
        number = pairs[start:end]
        # Require a single baseline and strictly decreasing positions.
        # Do not move ambiguous overprints or separate columns.
        if all(0 < a["origin"][0] - b["origin"][0] <= 1.5 * span["size"]
               and abs(a["origin"][1] - b["origin"][1]) <= 0.1 * span["size"]
               for ((span, a), (_, b)) in pairwise(number)):
            pairs[start:end] = reversed(number)
            changed = True
    if changed:
        line["spans"] = list(glyph_runs(pairs))


_OPEN = {"(": ")", "[": "]", "{": "}"}
_CLOSE = frozenset(_OPEN.values())


def _logical_brackets(line):
    """Undo mirrored glyphs only for complete, backwards pairs on an RTL row."""
    chars = [c for span in line["spans"] for c in span.get("chars", ())]
    stack: list[int] = []
    pairs = []
    for i, char in enumerate(chars):
        value = char["c"]
        if value in _CLOSE:
            stack.append(i)
        elif value in _OPEN:
            if not stack:
                return
            j = stack.pop()
            start = chars[j]
            if (_OPEN[value] != start["c"] or i == j + 1
                    or chars[j+1]["c"].isspace() or chars[i-1]["c"].isspace()
                    or not char.get("origin") or not start.get("origin")
                    or start["origin"][0] <= char["origin"][0]
                    or abs(start["origin"][1] - char["origin"][1]) > 1):
                return
            pairs.append((start, char))
    # Mixed, unmatched or already logical punctuation is left as supplied.
    if not stack:
        for right, left in pairs:
            right["c"], left["c"] = left["c"], right["c"]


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
    result: list[dict] = []
    previous_rtl = False
    for line in lines:
        rtl = False
        if tuple(line.get("dir", ())) == (1, 0) and not line.get("wmode"):
            non_ascii = False
            for span in line["spans"]:
                if any(not c["c"].isascii() for c in span.get("chars", ())):
                    non_ascii = True
                    rtl |= _logical_span(span)
            if non_ascii:
                _order_numbers(line, rtl)
        if result and (rtl or previous_rtl) and _touching(result[-1], line):
            previous = result[-1]
            previous["spans"].extend(line["spans"])
            previous["bbox"] = bounds((previous, line))
            previous_rtl = True
        else:
            if previous_rtl:
                _logical_brackets(result[-1])
            result.append(line)
            previous_rtl = rtl
    if previous_rtl:
        _logical_brackets(result[-1])
    return result
