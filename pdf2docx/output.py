"""Protect input files and stage completed conversion outputs beside their targets."""

from collections.abc import Iterator
from contextlib import contextmanager, ExitStack
from io import TextIOBase, UnsupportedOperation
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .errors import checkpoint


def absolute_output(output):
    """Anchor a path before caller callbacks run. Leave streams and defaults alone."""
    if isinstance(output, (str, bytes, os.PathLike)):
        return Path(os.fsdecode(output)).absolute()
    return output


def document_destination(output):
    """Accept a filesystem target or a writable binary stream."""
    output = absolute_output(output)
    if isinstance(output, Path):
        return output
    if isinstance(output, TextIOBase) or not callable(getattr(output, "write", None)):
        raise TypeError("The DOCX destination must be a path or a writable binary stream")
    writable = getattr(output, "writable", None)
    if callable(writable) and not writable():
        raise ValueError("The DOCX output stream is not writable")
    return output


def check_stream_position(output):
    """An old ZIP directory after the new DOCX would make the package unreadable."""
    if not callable(getattr(output, "tell", None)) or not callable(getattr(output, "seek", None)):
        return
    seekable = getattr(output, "seekable", None)
    if callable(seekable) and not seekable():
        return
    try:
        position = output.tell()
        output.seek(0, os.SEEK_END)
    except UnsupportedOperation:
        return  # Sequential writer without seekable().
    try:
        if position < output.tell():
            raise ValueError("DOCX output stream must be at the end. Use a fresh or truncated buffer.")
    finally:
        output.seek(position)


def write_all(output, data):
    """A raw binary stream can accept only part of one write."""
    pending = memoryview(data)
    while pending:
        written = output.write(pending)
        if written is None:
            raise BlockingIOError("The DOCX output stream would block")
        if type(written) is not int or not 0 < written <= len(pending):
            raise OSError("Invalid byte count from the DOCX output stream")
        pending = pending[written:]


class _PackageStream:
    """Let zipfile write to a binary stream with short or sequential writes."""

    def __init__(self, output):
        self.output = output

    def tell(self):
        # An absent tell/seek raises AttributeError, which selects zipfile's
        # sequential mode. Once detached, only archive cleanup can call here.
        return self.output.tell() if self.output is not None else 0

    def seek(self, *args):
        return self.output.seek(*args) if self.output is not None else 0

    def write(self, data):
        if self.output is not None:
            write_all(self.output, data)
        return len(data)

    def flush(self):
        flush = getattr(self.output, "flush", None)
        if flush is not None:
            flush()


def save_docx_stream(document, output):
    """Never let deferred archive cleanup write to an abandoned stream."""
    check_stream_position(output)
    package = _PackageStream(output)
    try:
        document.save(package)
    finally:
        # On an exception zipfile may attempt to write the central directory
        # during garbage collection, even after the caller handles the error.
        package.output = None


def _identity(value):
    """Compare both path aliases and open descriptors, including hard links."""
    path = None
    if isinstance(value, (str, bytes, os.PathLike)):
        path = Path(os.fsdecode(value)).resolve()
        try:
            info = path.stat()
        except FileNotFoundError:
            return path, None
    else:
        # A file-like output may be the input opened again for writing.
        # Avoid forcing in-memory spooled streams to roll over to disk.
        if getattr(value, "name", None) is None:
            return None, None
        try:
            info = os.fstat(value.fileno())
        except (AttributeError, OSError, TypeError, ValueError):
            return None, None
    return path, info


def check_destinations(source, *destinations):
    """Reject a collision before starting any writes."""
    seen = [_identity(source)]
    for destination in destinations:
        path, info = _identity(destination)
        for index, (previous, status) in enumerate(seen):
            if ((path is not None and path == previous) or
                    (info is not None and status is not None and os.path.samestat(info, status))):
                if not index:
                    raise ValueError("The output must differ from the source PDF")
                raise ValueError("Each output must use a different file")
        seen.append((path, info))


@contextmanager
def staged_files(*destinations: Path) -> Iterator[list[Path]]:
    """Finish writing all files before replacing each destination atomically."""
    destinations = tuple(path.absolute() for path in destinations)
    with ExitStack() as stack:
        paths = []
        for output in destinations:
            if output.is_dir():
                raise IsADirectoryError(str(output))
            scratch = stack.enter_context(TemporaryDirectory(dir=output.parent))
            paths.append(Path(scratch) / output.name)
        yield paths
        commit_staged(*zip(paths, destinations))


def commit_staged(*pairs: tuple[Path, Path]):
    """Check all files and cancellation before the first replacement."""
    for staged, output in pairs:
        if not staged.is_file():
            raise FileNotFoundError(f"Missing staged output for {output}")
        if output.is_file():
            staged.chmod(output.stat().st_mode & 0o777)
    checkpoint()
    for staged, output in pairs:
        staged.replace(output)
