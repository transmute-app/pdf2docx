"""Keep the type information in wheels consistent with real conversion results."""

import ast
from importlib.resources import files
from inspect import signature

import pymupdf as fitz

import pdf2docx
from pdf2docx.api_types import Comparison, ConversionSettings, Inspection, PageComparison, PageInfo
from pdf2docx.table.extract import ExtractedTable


def test_package_types_match_public_exports():
    package = files("pdf2docx")
    assert package.joinpath("py.typed").is_file()
    tree = ast.parse(package.joinpath("__init__.pyi").read_text(encoding="utf-8"))
    exports, = (item for item in tree.body if isinstance(item, ast.Assign))
    assert ast.literal_eval(exports.value) == pdf2docx.__all__
    shortcut, = (item for item in tree.body if isinstance(item, ast.FunctionDef))
    assert shortcut.name == "parse"
    assert [arg.arg for arg in shortcut.args.args] + [shortcut.args.kwarg.arg] == list(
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
        assert converter.default_settings.keys() == ConversionSettings.__annotations__.keys()
        inspection = converter.inspect()
        assert inspection.keys() == Inspection.__annotations__.keys()
        assert inspection["pages"][0].keys() == PageInfo.__annotations__.keys()
        comparison = converter.compare(content)
        assert comparison.keys() == Comparison.__annotations__.keys()
        assert comparison["pages"][0].keys() == PageComparison.__annotations__.keys()
        table, = converter.extract_tables(include_metadata=True)
        assert table.keys() == ExtractedTable.__required_keys__
