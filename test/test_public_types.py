"""Keep the type information in wheels consistent with real conversion results."""

import ast
from importlib.resources import files
from inspect import signature
from typing import get_type_hints

import pymupdf as fitz

import pdf2docx
from pdf2docx.api_types import (
    CancelCallback, Comparison, ConversionSettings, DocumentOutput, Inspection, PageComparison,
    PageInfo, PageSelection, PathInput, ProgressCallback,
)
from pdf2docx.table.extract import ExtractedTable


def test_package_types_match_public_exports():
    package = files("pdf2docx")
    assert package.joinpath("py.typed").is_file()
    tree = ast.parse(package.joinpath("__init__.pyi").read_text(encoding="utf-8"))
    exports, = (item for item in tree.body if isinstance(item, ast.Assign))
    assert ast.literal_eval(exports.value) == pdf2docx.__all__
    shortcuts = [item for item in tree.body if isinstance(item, ast.FunctionDef)]
    assert {item.name for item in shortcuts} == {"parse"}
    for shortcut in shortcuts:
        args = shortcut.args
        assert [arg.arg for arg in (*args.args, *args.kwonlyargs, args.kwarg)] == list(
            signature(pdf2docx.parse).parameters
        )


def test_settings_and_report_keys_match_runtime():
    with fitz.open() as pdf:
        page = pdf.new_page(width=120, height=120)
        page.insert_text((16, 20), "Values")
        for x in (10, 60, 110):
            page.draw_line((x, 30), (x, 110))
        for y in (30, 70, 110):
            page.draw_line((10, y), (110, y))
        page.insert_text((16, 53), "1")
        content = pdf.tobytes()

    with pdf2docx.Converter(stream=content) as converter:
        settings = converter.default_settings
        assert settings.keys() == ConversionSettings.__optional_keys__
        assert len(settings) == 32
        assert not {"debug", "max_border_width", "min_svg_w", "line_overlap_threshold"} & settings.keys()
        inspection = converter.inspect()
        assert inspection.keys() == Inspection.__annotations__.keys()
        assert inspection["pages"][0].keys() == PageInfo.__annotations__.keys()
        comparison = converter.compare(content)
        assert comparison.keys() == Comparison.__annotations__.keys()
        assert comparison["pages"][0].keys() == PageComparison.__annotations__.keys()
        table, = converter.extract_tables(include_metadata=True)
        assert table.keys() == ExtractedTable.__required_keys__


def test_runtime_signatures_accept_the_same_inputs_as_the_wheel():
    hints = get_type_hints(pdf2docx.parse)
    assert hints["pdf_file"] == PathInput
    assert hints["docx_file"] == DocumentOutput | None
    assert hints["pages"] == PageSelection | None
    cls = pdf2docx.Converter
    for method in (cls.inspect, cls.compare, cls.parse, cls.load_pages, cls.convert,
                   cls.convert_batched, cls.extract_tables, cls.export_tables_csv):
        hints = get_type_hints(method)
        assert hints["pages"] == PageSelection | None
        assert hints["start"] == hints["end"] == int | None
        if "should_cancel" in signature(method).parameters:
            assert hints["should_cancel"] == CancelCallback | None
    for method, arg in ((cls.make_docx, "filename_or_stream"), (cls.debug_page, "docx_filename"),
                        (cls.convert, "docx_filename"), (cls.convert_batched, "output")):
        hints = get_type_hints(method)
        assert hints["on_progress"] == ProgressCallback | None
        assert hints[arg] == (DocumentOutput if arg == "output" else DocumentOutput | None)
