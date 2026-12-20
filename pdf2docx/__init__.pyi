from typing_extensions import Unpack

from .api_types import CancelCallback, ConversionSettings, DocumentOutput, PageSelection, PathInput, ProgressCallback
from .converter import Converter as Converter
from .errors import (
    ConversionCancelled as ConversionCancelled,
    ConversionException as ConversionException,
    MakedocxException as MakedocxException,
)
from .page.Page import Page as Page

__all__ = ["__version__", "Converter", "Page", "parse", "ConversionCancelled", "ConversionException", "MakedocxException"]

__version__: str

class _ParseOptions(ConversionSettings, total=False):
    zero_based_index: bool
    clear_mupdf_cache: bool
    on_progress: ProgressCallback | None
    timeout: float | None
    should_cancel: CancelCallback | None

def parse(pdf_file: PathInput, docx_file: DocumentOutput | None = ..., password: str | None = ...,
          start: int | None = ..., end: int | None = ..., pages: PageSelection | None = ...,
          batch_size: int | None = ..., **kwargs: Unpack[_ParseOptions]) -> None: ...
