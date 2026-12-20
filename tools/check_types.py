"""Example client checked against an installed wheel with mypy --strict."""

from io import BytesIO, StringIO
from pathlib import Path

from typing_extensions import assert_type

from pdf2docx import Converter, Page, __version__, parse
from pdf2docx.api_types import ConversionSettings, ParseSettings, TableRows
from pdf2docx.common.share import rgb_value
from pdf2docx.table.Cell import Cell
from pdf2docx.table.extract import ExtractedTable


def check_layout_defaults() -> None:
    assert_type(Page(margin=None).id, int)
    assert_type(Cell(raw=None).bg_color, int | None)
    assert_type(Cell().border_width[3], float)
    assert_type(rgb_value((0.2, 0.3, 0.4)), int)
    assert_type(rgb_value([1, 1, 1]), int)


class SequentialOutput:
    def write(self, data: memoryview) -> int:
        return len(data)


def check_conversion(path: Path, pdf: bytes, with_locations: bool) -> None:
    assert_type(__version__, str)
    options: ConversionSettings = {"page_bookmarks": True, "line_numbers": "word", "ocr": 1, "ocr_language": "eng"}
    parse(path, path.with_suffix(".docx"), pages=(1, 3), zero_based_index=False, **options)

    with Converter(stream=BytesIO(pdf)) as buffered:
        buffered.convert(BytesIO())
        sink = SequentialOutput()
        buffered.convert(sink)
        buffered.convert_batched(sink)
        buffered.parse().make_docx(sink)
        buffered.debug_page(0, sink, "debug.pdf", "layout.json")

    with Converter(stream=pdf) as converter:
        converter.convert(BytesIO(), pages=(idx for idx in range(3)), **options)
        parse(path, BytesIO(), batch_size=2, clear_mupdf_cache=True)
        parse(path, BytesIO(), None, 0, 4, [0, 3], 2, page_bookmarks=True)
        parse(path, BytesIO(), multi_processing=True, cpu_count=2)
        converter.convert_batched(BytesIO(), batch_size=2, clear_mupdf_cache=True)
        converter.convert_batched("report.docx", on_progress=lambda done, total: print(done, total))
        assert_type(converter.skipped_pages, tuple[int, ...])
        assert_type(converter.inspect()["pages"][0]["fonts"], list[str])
        assert_type(converter.compare(pdf)["pages"][0]["ssim"], float | None)
        analysis: ParseSettings = {"sort": True, "parse_lattice_table": False}
        converter.parse(**analysis).make_docx(BytesIO(), page_bookmarks=True)
        converter.load_pages().parse_document(ocr=2).parse_pages(parse_stream_table=False)
        assert_type(converter.parse().pages[0], Page)
        assert_type(converter.pages[:2], list[Page])
        for page in converter.pages:
            assert_type(page.id, int)
            assert_type(page.finalized, bool)
            assert_type(page.extract_tables(), list[TableRows])
            assert_type(page.extract_tables(include_metadata=True), list[ExtractedTable])
        assert_type(converter.export_tables_csv("report.csv"), int)
        assert_type(converter.extract_tables()[0][0][0], str | None)
        tables = converter.extract_tables(include_metadata=True, join_tables=True)
        assert_type(tables, list[ExtractedTable])
        assert_type(tables[0]["title"], str | None)
        if "parts" in tables[0]:
            assert_type(tables[0]["parts"][0]["row_end"], int)
        assert_type(converter.extract_tables(include_metadata=with_locations),
                    list[TableRows] | list[ExtractedTable])

        # Strict mode flags an unused ignore if the API starts accepting these.
        converter.convert("report.docx", max_border_width=2.0)  # type: ignore[call-arg]
        converter.convert("report.docx", debug=True)  # type: ignore[call-arg]
        converter.convert("report.docx", ignroe_images=True)  # type: ignore[call-arg]
        converter.convert("report.docx", headers_footers="yes")  # type: ignore[arg-type]
        converter.convert("report.docx", pages=["first"])  # type: ignore[list-item]
        converter.convert_batched(BytesIO(), clear_mupdf_cache="yes")  # type: ignore[arg-type]
        converter.convert_batched(StringIO())  # type: ignore[arg-type]
        parse(path, ocr="yes")  # type: ignore[call-overload]
        parse(path, batch_size=2, multi_processing=True)  # type: ignore[call-overload]
        parse(path, clear_mupdf_cache=True)  # type: ignore[call-overload]
        converter.parse(tables_only=True, page_bookmarks=True)  # type: ignore[call-arg]
        converter.parse_document(parse_stream_table=False)  # type: ignore[call-arg]
        converter.parse_pages(ocr=1)  # type: ignore[call-arg]
        converter.make_docx(BytesIO(), ocr=1, text_scale=0.75, ignore_images=True)  # type: ignore[call-arg]
        converter.extract_tables(multi_processing=True, cpu_count=1, page_bookmarks=True)  # type: ignore[call-overload]
        converter.export_tables_csv("tables.csv", tables_only=True)  # type: ignore[call-arg]
        converter.pages[0].extract_tables(include_metdata=True)  # type: ignore[call-overload]
        converter.convert_batched(BytesIO(), multi_processing=True)  # type: ignore[call-arg]
        converter.convert_batched(BytesIO(), ignore_page_error=True)  # type: ignore[call-arg]
        converter.debug_page(0, multi_processing=True)  # type: ignore[call-arg]
