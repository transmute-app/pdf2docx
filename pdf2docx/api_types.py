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


class ParseSettings(TypedDict, total=False):
    """Optional keywords shared by the converter and table extraction."""

    debug: bool
    ocr: Literal[0, 1, 2]
    ocr_language: str
    ocr_dpi: int
    tessdata: PathInput | None
    sort: bool
    headers_footers: Literal["off", "word", "remove"]
    line_numbers: Literal["off", "word", "remove"]
    page_bookmarks: bool
    heading_styles: Literal["off", "outline"]
    ignore_page_error: bool
    multi_processing: bool
    cpu_count: int
    min_section_height: float
    connected_border_tolerance: float
    max_border_width: float
    min_border_clearance: float
    float_image_ignorable_gap: float
    font_substitutions: Mapping[str, str]
    text_scale: float
    page_margin_factor_top: float
    page_margin_factor_bottom: float
    shape_min_dimension: float
    max_line_spacing_ratio: float
    line_overlap_threshold: float
    line_break_width_ratio: float
    line_break_free_space_ratio: float
    line_separate_threshold: float
    new_paragraph_free_space_ratio: float
    lines_left_aligned_threshold: float
    lines_right_aligned_threshold: float
    lines_center_aligned_threshold: float
    ignore_images: bool
    image_format: Literal["preserve", "png", "jpeg"]
    image_jpeg_quality: int
    image_max_dpi: float
    image_png_compress_level: int
    clip_image_res_ratio: float
    min_svg_gap_dx: float
    min_svg_gap_dy: float
    min_svg_w: float
    min_svg_h: float
    tables_only: bool
    extract_stream_table: bool
    rasterize_equations: bool
    rasterize_bar_charts: bool
    parse_lattice_table: bool
    parse_stream_table: bool
    delete_end_line_hyphen: bool
    raw_exceptions: bool
    list_not_table: bool


class ConversionSettings(ParseSettings, total=False):
    """Optional layout and Word output settings for a conversion."""

    join_tables: bool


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
