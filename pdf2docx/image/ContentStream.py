"""Read PDF painting operators without rewriting names, strings or image data."""

from collections.abc import Iterator
import re
import zlib


_SPACE = b"\x00\t\n\f\r "
_TOKEN = re.compile(
    rb"[\x00\t\n\f\r ]+|%[^\r\n]*|<<|>>|<[^>]*>?|"
    rb"/[^\x00\t\n\f\r ()<>{}\[\]/%]*|[()<>{}\[\]]|[^\x00\t\n\f\r ()<>{}\[\]/%]+"
)
# Comments, strings, names and the initial bytes of BI/BT, Tr/Tm/Td or Do.
# Scan past runs of coordinates and path operators in the regex engine.
_PAINT_START = re.compile(rb"[%(</BTD]")
_DELIMITERS = _SPACE + b"()<>{}[]/%"
_STRING_SPECIAL = re.compile(rb"\\[\s\S]|[()]")
_INLINE_END = re.compile(rb"[\x00\t\n\f\r ]EI(?=[\x00\t\n\f\r /%]|$)")
_AFTER_PIXELS = re.compile(rb"[\x00\t\n\f\r ]*EI(?=[\x00\t\n\f\r ()<>{}\[\]/%]|$)")
_JPEG_END = re.compile(rb"\xff\xd9" + _AFTER_PIXELS.pattern)
_INLINE_KEYS = {b"W", b"Width", b"H", b"Height", b"F", b"Filter", b"IM", b"ImageMask",
                b"BPC", b"BitsPerComponent", b"CS", b"ColorSpace"}
_COMPONENTS = {b"G": 1, b"DeviceGray": 1, b"RGB": 3, b"DeviceRGB": 3,
               b"CMYK": 4, b"DeviceCMYK": 4, b"I": 1, b"Indexed": 1}
_ASCII_END = {b"AHx": b">", b"ASCIIHexDecode": b">", b"A85": b"~>", b"ASCII85Decode": b"~>"}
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


def _flate_end(stream: bytes, offset: int) -> re.Match[bytes] | None:
    """Locate the encoded end without retaining the decoded image."""
    decoder = zlib.decompressobj()
    data = memoryview(stream)
    while offset < len(stream):
        end = min(offset + 16384, len(stream))
        try:
            decoder.decompress(data[offset:end], max_length=65536)
        except zlib.error:
            break
        if decoder.eof:
            return _AFTER_PIXELS.match(stream, end - len(decoder.unused_data))
        offset = end - len(decoder.unconsumed_tail)
    return None


def _inline_end(stream: bytes, offset: int, fields: dict[bytes, bytes]) -> re.Match[bytes] | None:
    """Skip inline samples even when their bytes contain a space-delimited EI."""
    encoding = fields.get(b"F", fields.get(b"Filter"))
    if encoding in (b"Fl", b"FlateDecode"):
        if offset >= len(stream) or stream[offset] not in _SPACE:
            return None
        return _flate_end(stream, offset + (2 if stream.startswith(b"\r\n", offset) else 1))
    if encoding in (b"DCT", b"DCTDecode"):
        return _JPEG_END.search(stream, offset)
    if encoding in _ASCII_END:
        marker = _ASCII_END[encoding]
        end = stream.find(marker, offset)
        return None if end < 0 else _AFTER_PIXELS.match(stream, end + len(marker))

    def number(short: bytes, full: bytes) -> int:
        value = fields.get(short, fields.get(full, b"")).lstrip(b"+")
        return int(value) if len(value) <= 9 and value.isdigit() else 0

    if encoding is None:
        width, height = number(b"W", b"Width"), number(b"H", b"Height")
        if fields.get(b"IM", fields.get(b"ImageMask")) == b"true":
            depth = components = 1
        else:
            depth = number(b"BPC", b"BitsPerComponent")
            space = fields.get(b"CS", fields.get(b"ColorSpace", b""))
            components = _COMPONENTS.get(space, 0)
        if width and height and depth in (1, 2, 4, 8, 16) and components:
            # ISO 32000-1 §8.9.7. One delimiter follows ID. Each row is
            # independently padded to a whole byte, including stencil masks.
            length = height * ((width * depth * components + 7) // 8)
            if length > len(stream) - offset - 1 or stream[offset] not in _SPACE:
                return None
            end = offset + 1 + length
            match = _AFTER_PIXELS.match(stream, end)
            if match is None and stream.startswith(b"\r\n", offset):
                match = _AFTER_PIXELS.match(stream, end + 1)
            return match

    # Preserve the delimiter fallback for other filters and named color spaces.
    return _INLINE_END.search(stream, offset)


_Token = tuple[int, int, bytes]


def _tokens(stream: bytes, *, paint_only: bool = False) -> Iterator[_Token]:
    offset = 0
    inline: dict[bytes, bytes] | None = None
    key = b""
    after_name = False
    while offset < len(stream):
        suffix = False
        if paint_only and inline is None and not after_name:
            event = _PAINT_START.search(stream, offset)
            if event is None:
                return
            offset = event.start()
            # A suffix inside a regular token cannot be an operator.
            suffix = (offset > 0 and stream[offset] in b"BTD"
                      and stream[offset - 1] not in _DELIMITERS)
        match = _TOKEN.match(stream, offset)
        # Every byte is either whitespace, a delimiter or a regular character.
        assert match is not None
        offset = match.end()
        if suffix:
            continue
        token = match[0]
        if token[0] in _SPACE or token.startswith(b"%"):
            continue
        # Keep the next operand after a name. /Photo 1 Do must not be
        # misread as /Photo Do, including across comments.
        after_name = token.startswith(b"/")
        if token == b"(":
            offset = _string_end(stream, offset)
        if inline is not None:
            if token == b"ID":
                end = _inline_end(stream, offset, inline)
                if end is None:
                    return
                offset = end.end()
                inline = None
            else:
                # Only the first filter or color space name in an array
                # determines how to find the end of the inline data.
                if key and token != b"[":
                    inline[key] = decode_name(token) if after_name else token
                    key = b""
                elif not key and after_name:
                    field = decode_name(token)
                    if field in _INLINE_KEYS:
                        key = field
                continue
        elif token == b"BI":
            inline = {}
            key = b""
        yield match.start(), offset, token


def decode_name(token: bytes) -> bytes:
    """Decode a slash-prefixed PDF name before comparing resource keys."""
    return _HEX_ESCAPE.sub(lambda m: bytes([int(m[1], 16)]), token[1:])


def _property_mcid(tokens: Iterator[_Token]) -> int | None:
    """Read a direct MCID key, skipping composite values in the property list."""
    nested: list[bytes] = []
    key = None
    mcid = None
    valid = True
    for _, _, token in tokens:
        if not nested:
            if token == b">>":
                return mcid if valid and key is None else None
            if key is None:
                if token.startswith(b"/"):
                    key = decode_name(token)
                else:
                    valid = False
            else:
                if key == b"MCID":
                    if mcid is None and len(token) <= 9 and token.isdigit():
                        mcid = int(token)
                    else:
                        valid = False
                key = None
        if token == b"<<":
            nested.append(b">>")
        elif token == b"[":
            nested.append(b"]")
        elif token in (b">>", b"]"):
            if not nested or nested.pop() != token:
                valid = False
    return None


def marked_images(stream: bytes) -> Iterator[tuple[bytes, int]]:
    """Yield one picture per unambiguous, closed marked-content identifier."""
    previous = b""
    pending: int | None = None
    active: int | None = None
    image: bytes | None = None
    candidates: dict[int, bytes | None] = {}
    tokens = _tokens(stream)
    for _, _, token in tokens:
        if token == b"<<":
            pending = _property_mcid(tokens)
            previous = b">>"
            continue
        if token in (b"BDC", b"BMC"):
            # Starting a nested span also disqualifies the outer one. Its
            # description may cover a group of images or an entire section.
            active = pending if token == b"BDC" and previous == b">>" else None
            if active is not None:
                # A repeated identifier cannot be mapped to a single paint,
                # even if the second occurrence is text or is incomplete.
                repeated = active in candidates
                candidates[active] = None
                if repeated:
                    active = None
            pending = image = None
        elif token in (b"BT", b"BI"):
            active = None
        elif token == b"Do" and active is not None:
            if image is None and previous.startswith(b"/"):
                image = decode_name(previous)
            else:
                active = None
        elif token == b"EMC":
            if active is not None and image is not None:
                candidates[active] = image
            active = None
        previous = token

    for mcid, name in candidates.items():
        if name is not None:
            yield name, mcid


def has_inline_image(stream):
    """Recognize a BI operator without decoding images or matching resource names."""
    return b"BI" in stream and any(token == b"BI" for _, _, token in _tokens(stream, paint_only=True))


def hide_paint(stream, hide_text, image_names, *, hide_inline=False):
    """Temporarily suppress text, selected XObjects and optionally inline images."""
    has_text = hide_text and any(op in stream for op in (b"BT", b"Tr", b"Tm", b"Td"))
    if not has_text and not (image_names and b"Do" in stream) and not (hide_inline and b"BI" in stream):
        return stream
    output = bytearray()
    cursor = 0
    name_start = inline_start = None
    for start, end, token in _tokens(stream, paint_only=True):
        if image_names and token.startswith(b"/"):
            name = decode_name(token)
            name_start = start if name in image_names else None
            continue
        if hide_inline and token == b"BI":
            inline_start = start
        elif inline_start is not None and token == b"ID":
            output.extend(stream[cursor:inline_start])
            output.extend(b" ")
            cursor = end
            inline_start = None
        elif name_start is not None and token == b"Do":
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
    for _, _, token in _tokens(stream, paint_only=True):
        if token == b"Do":
            if not previous.startswith(b"/"):
                return None
            names.append(decode_name(previous))
        previous = token
    return names


def form_paints(page, items, limit):
    """Follow scoped Do names through nested forms in paint order.

    A form can reuse a resource name from the page or from another form.
    Cache repeated forms, and abandon cyclic, excessive or incomplete trees.
    """
    pictures = {(item[-1], item[7].encode()): item[0] for item in items}
    forms = {(owner, name.encode()): xref for xref, name, owner, _ in page.get_xobjects()}
    cache: dict[int, list[int] | None] = {}

    def expand(owner, depth):
        if owner in cache:
            return cache[owner]
        if depth > 32:
            return None
        cache[owner] = None  # A second visit before completion is a cycle.
        stream = page.parent.xref_stream(owner) if owner else page.read_contents()
        names = painted_resources(stream or b"")
        if names is None:
            return None
        paints = []
        for name in names:
            key = owner, name
            if key in pictures:
                paints.append(pictures[key])
            elif key in forms:
                child = expand(forms[key], depth + 1)
                if child is None:
                    return None
                paints.extend(child)
            else:
                return None
            if len(paints) > limit:
                return None
        cache[owner] = paints
        return paints

    return expand(0, 0)
