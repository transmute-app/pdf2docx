"""Public type definitions for conversion settings and JSON-compatible reports."""

from collections.abc import Callable, Iterable, Mapping
from os import PathLike
from typing import BinaryIO, Literal, Protocol, TypeAlias, TypedDict


class BinaryWriter(Protocol):
    """Minimum interface for a custom DOCX destination."""

    def write(self, data: memoryview, /) -> int | None:
        """Return the accepted byte count, or None if the write would block."""
        ...


PathInput: TypeAlias = str | PathLike[str]
DocumentOutput: TypeAlias = PathInput | BinaryIO | BinaryWriter
PageSelection: TypeAlias = int | Iterable[int]
ProgressCallback: TypeAlias = Callable[[int, int], object]
CancelCallback: TypeAlias = Callable[[], bool]
TableRows: TypeAlias = list[list[str | None]]


class _AnalysisOptions(TypedDict, total=False):
    ocr: Literal[0, 1, 2]
    ocr_language: str
    ocr_dpi: int
    tessdata: PathInput | None
    sort: bool
    headers_footers: Literal["off", "word", "remove"]
    line_numbers: Literal["off", "word", "remove"]
    heading_styles: Literal["off", "outline"]
    font_substitutions: Mapping[str, str]
    text_scale: float
    page_margin_factor_top: float
    page_margin_factor_bottom: float
    ignore_images: bool
    image_format: Literal["preserve", "png", "jpeg"]
    image_jpeg_quality: int
    image_max_dpi: float
    image_png_compress_level: int
    clip_image_res_ratio: float
    rasterize_equations: bool
    rasterize_bar_charts: bool


class _LayoutOptions(TypedDict, total=False):
    parse_lattice_table: bool
    parse_stream_table: bool
    delete_end_line_hyphen: bool
    list_not_table: bool


class _ErrorPolicy(TypedDict, total=False):
    raw_exceptions: bool
    ignore_page_error: bool


class _TableFilter(TypedDict, total=False):
    extract_stream_table: bool


class _WordOptions(_TableFilter, total=False):
    page_bookmarks: bool
    tables_only: bool
    join_tables: bool


class _DocumentSettings(_ErrorPolicy, _AnalysisOptions):
    """Extract page content and analyze document structure."""


class _PageSettings(_ErrorPolicy, _LayoutOptions):
    """Arrange extracted content into tables, paragraphs and lines."""


class ParseSettings(_DocumentSettings, _LayoutOptions):
    """Options for Converter.parse(), which retains the layout for inspection."""


class _RenderSettings(_ErrorPolicy, _WordOptions):
    """Render a parsed or restored layout."""


class _TableSettings(ParseSettings, _TableFilter):
    """Analyze a PDF and select the matching tables."""


class _BatchSettings(_AnalysisOptions, _LayoutOptions, _WordOptions, total=False):
    """Batch and debug conversion both run serially and stop on page errors."""

    raw_exceptions: bool


class ConversionSettings(ParseSettings, _WordOptions, total=False):
    """All optional keywords in Converter.default_settings for regular conversion."""

    multi_processing: bool
    cpu_count: int


class PageInfo(TypedDict):
    page_index: int
    width: float
    height: float
    rotation: int
    kind: Literal["text", "image", "mixed", "other"]
    visible_characters: int
    hidden_characters: int
    replacement_characters: int
    image_count: int
    fonts: list[str]
    font_resources_without_files: list[str]


class Inspection(TypedDict):
    page_count: int
    pages: list[PageInfo]


class PageComparison(TypedDict):
    page_index: int | None
    rendered_page_index: int | None
    source_size: list[float] | None
    rendered_size: list[float] | None
    ssim: float | None
    character_recall: float | None
    character_precision: float | None


class Comparison(TypedDict):
    page_count: int
    selected_page_count: int
    rendered_page_count: int
    pages: list[PageComparison]
