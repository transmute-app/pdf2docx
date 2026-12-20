"""Defaults and validation are identical for the public parsing entry points."""

from io import BytesIO

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.main import PDF2DOCX


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "layers.pdf"
    with fitz.open() as pdf:
        page = pdf.new_page()
        page.insert_text((40, 40), "Shown")
        page.insert_text((40, 200), "Embedded OCR", render_mode=3)
        pdf.save(path)
    return path


@pytest.mark.parametrize("stepwise", [False, True])
def test_parser_defaults(source, stepwise):
    output = BytesIO()
    with Converter(source) as converter:
        if stepwise:
            parsed = converter.load_pages().parse_document().parse_pages()
        else:
            parsed = converter.parse()
        assert parsed is converter
        parsed.make_docx(output)
    assert [p.text for p in Document(output).paragraphs if p.text] == ["Shown"]


@pytest.mark.parametrize("batched", [False, True])
def test_read_existing_ocr_layer_without_creating_one(source, tmp_path, batched):
    output = tmp_path / "ocr.docx"
    with Converter(source) as converter:
        convert = converter.convert_batched if batched else converter.convert
        convert(output, ocr=2, sort=True)
    assert [p.text for p in Document(output).paragraphs if p.text] == ["Embedded OCR"]


@pytest.mark.parametrize(
    "method",
    [
        "convert",
        "convert_batched",
        "parse",
        "parse_document",
        "parse_pages",
        "make_docx",
        "extract_tables",
    ],
)
def test_reject_unknown_settings_consistently(source, method):
    output = source.with_suffix(".docx")
    with (
        Converter(source) as converter,
        pytest.raises(TypeError, match="max_border_with"),
    ):
        args = [output] if method in {"make_docx", "convert", "convert_batched"} else []
        getattr(converter, method)(*args, max_border_with=4)
    assert not output.exists()


@pytest.mark.parametrize(
    ("name", "value", "error"),
    [
        ("cpu_count", True, ValueError),
        ("cpu_count", -1, ValueError),
        ("ocr", -1, ValueError),
        ("ocr", 3, ValueError),
        ("ocr", False, ValueError),
        ("parse_stream_table", "False", TypeError),
        ("max_border_width", True, TypeError),
        ("connected_border_tolerance", float("nan"), ValueError),
        ("min_section_height", float("inf"), ValueError),
        ("min_svg_gap_dx", -1, ValueError),
        ("clip_image_res_ratio", 0, ValueError),
        ("max_line_spacing_ratio", 0.0, ValueError),
        ("line_overlap_threshold", 1.1, ValueError),
        ("page_margin_factor_top", -0.1, ValueError),
    ],
)
def test_invalid_settings_leave_existing_output_alone(source, name, value, error):
    dest = source.with_suffix(".docx")
    dest.write_bytes(b"previous")
    with Converter(source) as converter:
        for convert in (converter.convert, converter.convert_batched):
            with pytest.raises(error, match=name):
                convert(dest, **{name: value})
            assert not converter.pages
            assert dest.read_bytes() == b"previous"


def test_valid_settings_are_local_to_one_call(source):
    stream = BytesIO()
    with Converter(source) as converter:
        before = converter.default_settings
        converter.convert(
            stream,
            page_margin_factor_top=0,
            line_overlap_threshold=1,
            max_border_width=2,
            parse_lattice_table=False,
        )
        assert converter.default_settings == before
        assert converter.default_settings is not before
    assert Document(stream).paragraphs


def test_one_based_cli_table_selection(source):
    assert PDF2DOCX.table(source, pages=1, zero_based_index=False) == []
