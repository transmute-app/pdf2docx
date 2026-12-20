"""Only replace unmapped PDF character IDs backed by an unambiguous glyph."""

from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.font.glyphs import Glyph, _unicode, recover_glyphs


@pytest.mark.parametrize("name, expected", [
    ("uni0644.init", "ل"), ("uni0627.fina", "ا"), ("uni06440627.alt", "لا"),
    ("f_i", "fi"), ("u1F600", "😀"), ("summationdisplay", "∑"),
    ("integraltext", "∫"), ("productdisplay", "∏"), ("contourintegraldisplay", "∮"),
    (".notdef", ""), ("glyph084", ""), ("A_unknown", ""), ("uni001A", ""), ("uniD812", ""), ("uniFFFD", ""),
])
def test_standard_names_and_missing_components(name, expected):
    assert _unicode(name) == expected


def example():
    with fitz.open() as pdf:
        page = pdf.new_page(width=400, height=320)
        # Each fragment gets a separate font resource with the same face.
        for i, text in enumerate(["السنة", "التقرير", "لا", "العالم"]):
            y = 20 + i * 40
            page.insert_htmlbox((10, y, 390, y + 33), f'<div dir="rtl">{text}</div>')
        pdf.fullcopy_page(0)
        return pdf.tobytes()


@pytest.mark.parametrize("mode", ["normal", "workers", "batched", "saved"])
def test_unmapped_arabic_letters_and_coincident_ligature_glyphs(mode):
    data, output = example(), BytesIO()
    with Converter(stream=data) as converter:
        if mode == "batched":
            converter.convert_batched(output, batch_size=1)
        elif mode == "saved":
            converter.parse()
            with Converter(stream=data) as other:
                other.restore(converter.store())
                other.make_docx(output)
        else:
            converter.convert(output, multi_processing=mode == "workers", cpu_count=2)
    paragraphs = [p for p in Document(output).paragraphs if p.text.strip()]
    assert " ".join(" ".join(p.text for p in paragraphs).split()) == " ".join(["السنة التقرير لا العالم"] * 2)
    assert all(p._p.xpath("./w:pPr/w:bidi") for p in paragraphs)


@pytest.mark.parametrize("name, symbol, count", [
    ("demo.pdf", "∑", 2), ("demo-issue-340.pdf", "∫", 1),
])
def test_restore_named_tex_operators_in_word(name, symbol, count):
    result = BytesIO()
    with Converter(Path(__file__).parent / "samples" / name) as converter:
        converter.convert(result, pages=[4])
    text = "".join(Document(result).element.body.xpath(".//w:t/text()"))
    assert text.count(symbol) == count


def test_no_font_or_trace_lookup_for_mapped_text(monkeypatch):
    def unexpected(page):
        pytest.fail("unexpected extra trace")

    with fitz.open() as doc:
        doc.new_page().insert_text((50, 50), "Ordinary text")
        data = doc.tobytes()
    monkeypatch.setattr(fitz.Page, "get_texttrace", unexpected)
    with Converter(stream=data) as converter:
        converter.convert(BytesIO())


def test_same_names_require_agreement_and_cache_only_labels():
    def fonts():
        return [(1, "otf", "Type0", "ABCDEF+Demo Face"), (2, "otf", "Type0", "Demo-Face")]

    def trace():
        return [{"font": "DemoFace", "chars": [
            (0xFFFD, 7, (10, 20), ()), (0xFFFD, 8, (20, 20), ()),
            (0xFFFD, 9, (30, 20), ()), (65, 9, (30, 20), ()),
            (0xFFFD, 10, (40, 20), ()), (0xFFFD, 11, (40, 20), ()),
            (0xFFFD, 12, (50, 20), ()),
        ]}]

    def unexpected(xref):
        pytest.fail("all required glyphs should be cached")

    page = SimpleNamespace(parent=SimpleNamespace(extract_font=unexpected), get_fonts=fonts, get_texttrace=trace)
    cache = {(1, 7): Glyph("X"), (2, 7): Glyph("X"), (1, 8): Glyph("Y"), (2, 8): Glyph("Z")}
    chars = [{"c": c, "origin": (10 * i, 20)} for i, c in enumerate("abcdef", 1)]
    chars[4]["synthetic"] = True
    spans = [{"font": "DemoFace", "chars": chars, "char_flags": fitz.mupdf.FZ_STEXT_UNICODE_IS_CID},
             {"font": "Other", "chars": [], "char_flags": fitz.mupdf.FZ_STEXT_UNICODE_IS_CID}]
    recover_glyphs(page, [{"lines": [{"spans": spans}]}], cache)
    assert "".join(c["c"] for c in chars) == "Xbcdef"


@pytest.mark.parametrize("failure", ["missing", "malformed", "resource"])
def test_bad_font_keeps_the_page_and_original_text(monkeypatch, failure):
    def unavailable(doc, xref):
        if failure == "missing":
            return "Missing", "n/a", "Type0", b""
        if failure == "resource":
            raise MemoryError("allocation failed")
        raise RuntimeError("unreadable font data")

    from pdf2docx.page.RawPageFitz import RawPageFitz

    with fitz.open(stream=example()) as pdf:
        page = pdf[0]
        before = page.read_contents()
        cid = next(span["chars"][0]["c"]
                   for block in page.get_text("rawdict", flags=fitz.TEXT_CID_FOR_UNKNOWN_UNICODE)["blocks"]
                   for line in block["lines"] for span in line["spans"]
                   if span["char_flags"] & fitz.mupdf.FZ_STEXT_UNICODE_IS_CID)
        monkeypatch.setattr(fitz.Document, "extract_font", unavailable)
        if failure == "resource":
            with pytest.raises(MemoryError):
                RawPageFitz(page)._preprocess_text(ocr=0)
        else:
            raw = RawPageFitz(page)._preprocess_text(ocr=0)
            assert raw and page.read_contents() == before
            assert any(char["c"] == cid for block in raw for line in block["lines"]
                       for span in line["spans"] for char in span["chars"])


def test_named_glyphs_are_read_once_across_batches(monkeypatch):
    calls = []
    original = fitz.Document.extract_font

    def read(doc, xref):
        calls.append(xref)
        return original(doc, xref)

    data = example()
    monkeypatch.setattr(fitz.Document, "extract_font", read)
    with Converter(stream=data) as converter:
        converter.convert_batched(BytesIO(), batch_size=1)
        shared = {font[0] for font in converter.fitz_doc[0].get_fonts()}
    # One metrics lookup and one fallback lookup per shared font.
    assert shared and all(calls.count(xref) == 2 for xref in shared)


@pytest.mark.parametrize("name, symbol, height, label", [
    ("demo.pdf", "∑", 14, "E(L)"), ("demo-issue-340.pdf", "∫", 22, "exp("),
])
@pytest.mark.parametrize("mode", ["direct", "batched", "restored", "worker"])
def test_display_symbols_stay_in_the_equation_row(name, symbol, height, label, mode):
    source = Path(__file__).parent / "samples" / name
    output = BytesIO()
    with Converter(source) as converter:
        if mode == "batched":
            converter.convert_batched(output, pages=[4])
        elif mode == "restored":
            converter.parse(pages=[4])
            with Converter(source) as restored:
                restored.restore(converter.store())
                restored.make_docx(output)
        else:
            converter.convert(output, pages=[4], multi_processing=mode == "worker")
    body = Document(output).element.body
    runs = body.xpath(f'.//w:r[w:t="{symbol}"]')
    assert len(runs) == (1 if symbol == "∫" else 2)
    for run in runs:
        assert run.xpath("./w:rPr/w:sz/@w:val") == [str(height * 2)]
        row, = run.xpath("ancestor::w:tr[1]")
        assert label in "".join(row.xpath(".//w:t/text()"))


@pytest.mark.parametrize("name, top, bottom, expected", [
    ("summationdisplay", 0.0, -1.4, (0.0, 1.4)),
    ("integraldisplay", 0.0, -2.2, (0.0, 2.2)),
    ("integraltext", 0.0, -2.2, None),
    ("summationdisplay", 0.8, -0.7, None),
    ("summationdisplay", 0.0, -100, None),
    ("summationdisplay", 0.0, -1, None),
    ("integraldisplay", 0.0, float("inf"), None),
])
def test_tall_display_outlines_only(name, top, bottom, expected, monkeypatch):
    from pdf2docx.font.glyphs import _display_bounds

    font = SimpleNamespace(this=SimpleNamespace(fz_outline_glyph=lambda *args: True))
    monkeypatch.setattr(fitz.mupdf, "fz_bound_path", lambda *_: SimpleNamespace(y0=bottom, y1=top))
    assert _display_bounds(font, 5, name) == expected


def test_missing_outline_is_optional():
    from pdf2docx.font.glyphs import _display_bounds

    assert _display_bounds(None, 5, "integraldisplay") is None
    empty = SimpleNamespace(this=SimpleNamespace(fz_outline_glyph=lambda *args: None))
    assert _display_bounds(empty, 5, "summationdisplay") is None


@pytest.mark.parametrize("mode", ["vertical", "rotated", "mixed", "multi", "unknown", "zero"])
def test_do_not_resize_surrounding_text(mode):
    from pdf2docx.font.glyphs import _place_operator

    bounds = (0, 0, 7, 10)
    char = {"bbox": bounds, "origin": (0, 8), "c": "∑"}
    span = {"bbox": bounds, "size": 10, "chars": [char]}
    line = {"bbox": bounds, "dir": (1, 0), "spans": [span]}
    if mode == "vertical":
        line["wmode"] = 1
    elif mode == "rotated":
        line["dir"] = (0, 1)
    elif mode == "mixed":
        line["spans"].append({"chars": [{"c": "x"}]})
    elif mode == "multi":
        span["chars"].append({"c": "x"})
    elif mode == "zero":
        span["size"] = 0
    _place_operator(line, {} if mode == "unknown" else {id(char): (0, 1.4)})
    assert line["bbox"] == span["bbox"] == char["bbox"] == bounds
    assert span["size"] == (0 if mode == "zero" else 10)
