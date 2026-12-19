from importlib.metadata import PackageNotFoundError, version
import logging

from .converter import Converter
from .errors import ConversionCancelled, ConversionException, MakedocxException
from .page.Page import Page
from .main import parse

try:
    __version__ = version("transmute-pdf2docx")
except PackageNotFoundError:
    # A source-only checkout may have no installed distribution metadata.
    __version__ = "0+unknown"

__all__ = ["__version__", "Converter", "Page", "parse", "ConversionCancelled", "ConversionException", "MakedocxException"]

logging.getLogger(__name__).addHandler(logging.NullHandler())
