from collections.abc import Iterator
from logging import Logger
from typing import Any, overload

from ..common.Collection import BaseCollection
from .Page import Page

logger: Logger

class Pages(BaseCollection):
    def __iter__(self) -> Iterator[Page]: ...
    def __len__(self) -> int: ...
    @overload
    def __getitem__(self, idx: int) -> Page: ...
    @overload
    def __getitem__(self, idx: slice) -> list[Page]: ...
    def parse(self, fitz_doc: Any, *, fonts: Any = ..., outline: Any = ..., running: Any = ...,
              finalize: bool = ..., **settings: Any) -> None: ...
