"""Conversion errors and the opt-in page recovery policy."""

from contextlib import contextmanager
from contextvars import ContextVar
import logging
from math import isfinite
from time import monotonic

logger = logging.getLogger(__name__)


class ConversionException(RuntimeError):
    """Conversion failed. A page error includes its one-based PDF page number."""


class MakedocxException(ConversionException):
    """A parsed page could not be written to Word."""


# Each top-level operation owns its limits. Context-local state avoids carrying
# callbacks through layout dictionaries, serialization or spawned workers.
_limits = ContextVar("pdf2docx_limits", default=(None, None))


class ConversionCancelled(ConversionException):
    """A cancellation callback stopped the operation before output was committed."""


@contextmanager
def conversion_limits(timeout, should_cancel):
    if timeout is not None:
        if isinstance(timeout, bool) or not isinstance(timeout, (float, int)):
            raise TypeError("timeout must be a number of seconds")
        if not isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be finite and positive")
    if should_cancel is not None and not callable(should_cancel):
        raise TypeError("should_cancel must be callable")
    deadline = None if timeout is None else monotonic() + timeout
    token = _limits.set((deadline, should_cancel))
    try:
        checkpoint()
        yield
    finally:
        _limits.reset(token)


def checkpoint():
    """Check outside the recoverable page-error handler, even in best-effort mode."""
    deadline, should_cancel = _limits.get()
    if should_cancel is not None and should_cancel():
        raise ConversionCancelled("Conversion cancelled")
    if deadline is not None and monotonic() >= deadline:
        raise TimeoutError("Conversion timed out")


def wait_timeout():
    """Block indefinitely without limits. Otherwise wake for the next check."""
    deadline, should_cancel = _limits.get()
    if deadline is None and should_cancel is None:
        return None
    checkpoint()
    if deadline is None:
        return 0.1
    return min(0.1, max(0.0, deadline - monotonic()))


@contextmanager
def page_operation(page, operation, settings):
    """Preserve the original cause, or flag a skipped page in best-effort mode."""
    checkpoint()
    try:
        yield
    except (MemoryError, OSError):
        # Resource failures are not local to a page.
        raise
    except Exception as exc:
        if settings["raw_exceptions"]:
            raise
        if settings["ignore_page_error"] and not settings.get("debug"):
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
