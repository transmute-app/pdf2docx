"""Unicode names and optional font metrics must survive partial font metadata."""

from types import SimpleNamespace
from unittest.mock import patch

from fontTools.ttLib import TTFont, newTable
import pymupdf
import pytest

from pdf2docx.font.Fonts import Fonts


@pytest.mark.parametrize(
    "name", ["明朝体", "ヒラギノ", "한글", "Résumé", "ABCDEE+Calibri-Bold"]
)
def test_decode_by_record_encoding(name):
    font = TTFont()
    font["name"] = newTable("name")
    font["name"].setName(name, 1, 3, 1, 0x409)
    assert Fonts.get_font_family_name(font) == name.split("+")[-1].split("-")[0]


def make_font(os2=None, cmap=None):
    font = TTFont()
    if os2 is not None:
        font["OS/2"] = SimpleNamespace(**os2)
    font.getBestCmap = lambda: cmap
    return font


@pytest.mark.parametrize(
    ("field", "bit"),
    [
        ("ulCodePageRange1", 17),
        ("ulUnicodeRange1", 28),
        ("ulUnicodeRange2", 59 - 32),
        ("ulUnicodeRange3", 83 - 64),
    ],
)
def test_unicode_bits_are_independent_of_code_page_fields(field, bit):
    assert Fonts.is_cjk_font(make_font({field: 1 << bit}))


@pytest.mark.parametrize(
    ("cmap", "expected"),
    [
        (None, False),
        ({}, False),
        ({ord("a"): "a"}, False),
        ({ord("中"): "glyph"}, True),
        ({0x20001: "glyph"}, True),
    ],
)
def test_cmap_without_os2(cmap, expected):
    assert Fonts.is_cjk_font(make_font(cmap=cmap)) is expected


def test_broken_cmap_falls_back_to_latin():
    font = make_font({})

    def invalid():
        raise ValueError("bad mapping")

    font.getBestCmap = invalid
    assert not Fonts.is_cjk_font(font)


@pytest.mark.parametrize("system,expected", [("nt", 1.2), ("posix", 1.1)])
def test_metrics_use_platform_line_spacing(system, expected):
    font = make_font({"usWinAscent": 970, "usWinDescent": 230})
    font["head"] = SimpleNamespace(unitsPerEm=1000)
    font["hhea"] = SimpleNamespace(ascent=800, descent=-200, lineGap=100)
    with patch("pdf2docx.font.Fonts.os", SimpleNamespace(name=system)):
        assert Fonts.get_line_height_factor(font) == pytest.approx(expected)
        font.getBestCmap = lambda: {0x3042: "glyph"}
        assert Fonts.get_line_height_factor(font) == pytest.approx(1.3)


def test_font_without_family_uses_pdf_name(monkeypatch):
    font = TTFont()
    font["name"] = newTable("name")
    font["name"].setName("Only a full name", 4, 3, 1, 0x409)
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((40, 40), "Hello")
        monkeypatch.setattr(
            pymupdf.Document,
            "extract_font",
            lambda *args: ("AAAAAA+Report-Bold", "ttf", "", b"bad"),
        )
        with patch("pdf2docx.font.Fonts.TTFont", return_value=font):
            [found] = Fonts.extract(pdf)
        assert found.name == "Report"
        assert found.descriptor == "REPORT"
        assert found.line_height is None


@pytest.mark.parametrize("ext", ["cff", "n/a", "ttf"])
def test_unsupported_or_invalid_font_uses_fallback(ext, monkeypatch):
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((40, 40), "Test")
        monkeypatch.setattr(
            pymupdf.Document,
            "extract_font",
            lambda *args: ("Times-Roman", ext, "", b"broken"),
        )
        assert Fonts.extract(pdf).get("Times").line_height is None
