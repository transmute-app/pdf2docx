"""Read PDF painting operators without rewriting names, strings or image data."""

import re


_SPACE = b"\x00\t\n\f\r "
_TOKEN = re.compile(
    rb"[\x00\t\n\f\r ]+|%[^\r\n]*|<<|>>|<[^>]*>?|"
    rb"/[^\x00\t\n\f\r ()<>{}\[\]/%]*|[()<>{}\[\]]|[^\x00\t\n\f\r ()<>{}\[\]/%]+"
)
_STRING_SPECIAL = re.compile(rb"\\[\s\S]|[()]")
_INLINE_END = re.compile(rb"[\x00\t\n\f\r ]EI(?=[\x00\t\n\f\r /%]|$)")
_HEX_ESCAPE = re.compile(rb"#([A-Fa-f0-9]{2})")


def _string_end(stream, start):
    """Skip balanced literal strings including escaped parentheses."""
    depth = 1
    for special in _STRING_SPECIAL.finditer(stream, start):
        if special[0] == b"(":
            depth += 1
        elif special[0] == b")":
            depth -= 1
            if not depth:
                return special.end()
    return len(stream)


def _tokens(stream):
    offset = 0
    inline = False
    while offset < len(stream):
        match = _TOKEN.match(stream, offset)
        token = match[0]
        offset = match.end()
        if token[0] in _SPACE or token.startswith(b"%"):
            continue
        if token == b"(":
            offset = _string_end(stream, offset)
        elif token == b"BI":
            inline = True
        elif inline and token == b"ID":
            # Never search binary sample data for text operators. Stop on an
            # incomplete image rather than attempting to rewrite its bytes.
            end = _INLINE_END.search(stream, offset)
            if end is None:
                return
            offset = end.end()
            inline = False
        if not inline or token == b"BI":
            yield match.start(), offset, token


def has_inline_image(stream):
    """Recognize a BI operator without decoding images or matching resource names."""
    return b"BI" in stream and any(token == b"BI" for _, _, token in _tokens(stream))


def hide_paint(stream, hide_text, image_names):
    """Temporarily suppress text rendering and selected image Do operations."""
    has_text = hide_text and any(op in stream for op in (b"BT", b"Tr", b"Tm", b"Td"))
    if not has_text and not (image_names and b"Do" in stream):
        return stream
    output = bytearray()
    cursor = 0
    name_start = None
    for start, end, token in _tokens(stream):
        if image_names and token.startswith(b"/"):
            name = _HEX_ESCAPE.sub(lambda m: bytes([int(m[1], 16)]), token[1:])
            name_start = start if name in image_names else None
            continue
        if name_start is not None and token == b"Do":
            output.extend(stream[cursor:name_start])
            output.extend(b" ")
            cursor = end
        elif hide_text and token in (b"BT", b"Tr", b"Tm", b"Td"):
            output.extend(stream[cursor:end])
            output.extend(b" 3 Tr ")
            cursor = end
        name_start = None
    if not cursor:
        return stream
    output.extend(stream[cursor:])
    return bytes(output)


def painted_resources(stream):
    """Read the direct XObject names in paint order, ignoring string data."""
    names = []
    previous = b""
    for _, _, token in _tokens(stream):
        if token == b"Do":
            if not previous.startswith(b"/"):
                return None
            names.append(_HEX_ESCAPE.sub(lambda m: bytes([int(m[1], 16)]), previous[1:]))
        previous = token
    return names
