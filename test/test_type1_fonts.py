"""PostScript face names are often poor substitutes for embedded font families."""

from pathlib import Path

import pymupdf as fitz
import pytest

from pdf2docx.font.Fonts import Fonts


@pytest.mark.parametrize("ending", [b"\r", b"\r\n", b"\n"])
@pytest.mark.parametrize("qualifier", [b"", b"readonly "])
def test_type1_family_name(ending, qualifier):
    data = b"%!PS-AdobeFont" + ending + b"/FamilyName (Nimbus Roman No9 L) " + qualifier + b"def"
    assert Fonts._type1_family(data) == "Nimbus Roman No9 L"


@pytest.mark.parametrize("data", [
    b"",
    b"/FamilyName (\x00invalid) def",
    b"/FamilyName (\xff) def",
    b"/FamilyName (unclosed def",
    b"% /FamilyName (Comment) def",
    b"/FamilyName (Computer Modern) def\n/Encoding 256 array",
    b"currentfile eexec\n/FamilyName (Hidden) def",
    b"\n" * 16384 + b"/FamilyName (Outside header) def",
])
def test_ambiguous_or_unavailable_metadata(data):
    assert Fonts._type1_family(data) == ""


def test_nimbus_postscript_name_still_matches_after_family_resolution():
    with fitz.open(Path(__file__).parent / "samples" / "demo.pdf") as pdf:
        fonts = Fonts.extract(pdf, [0])
    for face in ("NimbusRomNo9L-Regu", "NimbusRomNo9L-MediItal"):
        assert fonts.get(face).name == "Nimbus Roman No9 L"
        assert fonts.get(face).line_height is None
