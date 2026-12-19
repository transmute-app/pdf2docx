"""Conversion errors and the opt-in page recovery policy."""

from contextlib import contextmanager
import logging

logger = logging.getLogger(__name__)


class ConversionException(RuntimeError):
    """Conversion failed. A page error includes its one-based PDF page number."""


class MakedocxException(ConversionException):
    """A parsed page could not be written to Word."""


@contextmanager
def page_operation(page, operation, settings):
    """Preserve the original cause, or flag a skipped page in best-effort mode."""
    try:
        yield
    except (MemoryError, OSError):
        # Resource failures are not local to a page.
        raise
    except Exception as exc:
        if settings["raw_exceptions"]:
            raise
        if settings["ignore_page_error"] and not settings["debug"]:
            page.failed = True
            logger.error(
                "Skipping page %d during %s (%s)",
                page.id + 1,
                operation,
                type(exc).__name__,
            )
            return
        error = MakedocxException if operation == "rendering" else ConversionException
        raise error(f"Error {operation} page {page.id + 1}: {exc}") from exc
