"""Defaults and validation are identical for the public parsing entry points."""

from io import BytesIO
import warnings

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.image.ImageSettings import ImageSettings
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
        with pytest.warns(DeprecationWarning, match="line_overlap_threshold, max_border_width"):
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


def test_legacy_defaults_can_be_unpacked_without_warnings(source, tmp_path):
    with Converter(source) as pdf, warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        # A saved dictionary from the previous version includes the old tuning keys.
        defaults = dict(pdf.default_settings, debug=False, max_border_width=6.0,
                        min_svg_w=2, min_svg_h=2, line_overlap_threshold=0.9)
        pdf.parse(**defaults).make_docx(BytesIO(), **defaults)
        pdf.load_pages().parse_document(**defaults).parse_pages(**defaults)
        assert pdf.pages[0].extract_tables(**defaults) == []
        assert pdf.extract_tables(**defaults) == []
        assert pdf.export_tables_csv(tmp_path / "empty.csv", **defaults) == 0
        pdf.convert_batched(BytesIO(), **defaults)
        pdf.debug_page(0, BytesIO(), **defaults)
        assert set(pdf.default_settings) < defaults.keys()


def test_misplaced_options_warn_once_per_call_and_do_not_change_a_layout(source):
    with Converter(source) as pdf:
        with pytest.warns(DeprecationWarning, match="parse.*page_bookmarks, tables_only") as caught:
            pdf.parse(tables_only=True, page_bookmarks=True)
        assert len(caught) == 1
        output = BytesIO()
        with pytest.warns(DeprecationWarning, match="make_docx.*ignore_images, ocr, text_scale"):
            pdf.make_docx(output, ocr=2, text_scale=0.75, ignore_images=True)
        body = Document(output).element.body
        assert body.xpath(".//w:t/text()") == ["Shown"]
        assert not body.xpath(".//w:bookmarkStart")
        marked = BytesIO()
        pdf.make_docx(marked, page_bookmarks=True)
        assert Document(marked).element.body.xpath(".//w:bookmarkStart")


def test_table_options_and_misspelled_page_keywords(source, tmp_path):
    with Converter(source) as pdf:
        with pytest.warns(DeprecationWarning, match="extract_tables.*cpu_count, multi_processing, page_bookmarks"):
            assert pdf.extract_tables(multi_processing=True, cpu_count=1, page_bookmarks=True) == []
        with pytest.raises(TypeError, match="include_metdata"):
            pdf.pages[0].extract_tables(include_metdata=True)
        with pytest.warns(DeprecationWarning, match="Page.extract_tables.*ocr"):
            assert pdf.pages[0].extract_tables(ocr=1) == []
        with pytest.warns(DeprecationWarning, match="export_tables_csv.*tables_only"):
            assert pdf.export_tables_csv(tmp_path / "tables.csv", tables_only=True) == 0


def test_legacy_stages_distinguish_extraction_and_layout(source):
    with Converter(source) as pdf:
        with pytest.warns(DeprecationWarning, match="parse_document.*parse_stream_table"):
            pdf.load_pages().parse_document(ocr=2, parse_stream_table=False)
        with pytest.warns(DeprecationWarning, match="parse_pages.*ocr"):
            pdf.parse_pages(ocr=1, parse_stream_table=False)
        output = BytesIO()
        pdf.make_docx(output)
        assert Document(output).element.body.xpath(".//w:t/text()") == ["Embedded OCR"]


@pytest.mark.parametrize("keyword", ["debug_doc", "_image_settings"])
def test_private_state_cannot_be_supplied_by_a_caller(source, keyword):
    with Converter(source) as pdf, pytest.raises(TypeError, match=keyword):
        pdf.parse(**{keyword: object()})


@pytest.mark.parametrize("method", ["parse", "convert", "convert_batched", "debug_page", "extract_tables"])
def test_image_settings_are_normalized_once_per_operation(source, method, monkeypatch):
    original = ImageSettings.__post_init__
    calls = []

    def count(options):
        calls.append(options.image_format)
        original(options)

    monkeypatch.setattr(ImageSettings, "__post_init__", count)
    with Converter(source) as pdf:
        args = {"convert": [BytesIO()], "convert_batched": [BytesIO()], "debug_page": [0, BytesIO()]}
        getattr(pdf, method)(*args.get(method, []), image_format="jpeg")
    assert calls == ["jpeg"]
