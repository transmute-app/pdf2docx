from typing import TypedDict, overload
from typing_extensions import Unpack

from .api_types import (
    CancelCallback, ConversionSettings, DocumentOutput, PageSelection, PathInput, ProgressCallback, _BatchSettings,
)
from .converter import Converter as Converter
from .errors import (
    ConversionCancelled as ConversionCancelled,
    ConversionException as ConversionException,
    MakedocxException as MakedocxException,
)
from .page.Page import Page as Page

__all__ = ["__version__", "Converter", "Page", "parse", "ConversionCancelled", "ConversionException", "MakedocxException"]

__version__: str

class _ShortcutOptions(TypedDict, total=False):
    zero_based_index: bool
    on_progress: ProgressCallback | None
    timeout: float | None
    should_cancel: CancelCallback | None

class _ParseOptions(_ShortcutOptions, ConversionSettings): ...

class _BatchedOptions(_ShortcutOptions, _BatchSettings, total=False):
    clear_mupdf_cache: bool

@overload
def parse(pdf_file: PathInput, docx_file: DocumentOutput | None = ..., password: str | None = ...,
          start: int | None = ..., end: int | None = ..., pages: PageSelection | None = ...,
          batch_size: None = ..., **kwargs: Unpack[_ParseOptions]) -> None: ...
@overload
def parse(pdf_file: PathInput, docx_file: DocumentOutput | None = ..., password: str | None = ...,
          start: int | None = ..., end: int | None = ..., pages: PageSelection | None = ..., *,
          batch_size: int, **kwargs: Unpack[_BatchedOptions]) -> None: ...
@overload
def parse(pdf_file: PathInput, docx_file: DocumentOutput | None, password: str | None,
          start: int | None, end: int | None, pages: PageSelection | None,
          batch_size: int, **kwargs: Unpack[_BatchedOptions]) -> None: ...
