"""Sequential PDF jobs for the desktop app. This module never calls Tk."""

from dataclasses import dataclass
from multiprocessing import get_context
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from .. import Converter, ConversionCancelled


@dataclass(frozen=True)
class Update:
    index: int
    status: str
    detail: str = ""
    output: Path | None = None


def _create(staged, target):
    try:
        os.link(staged, target)
        return
    except FileExistsError:
        raise
    except OSError:
        # Some removable drives and network shares lack hard links.
        destination = target.open("xb")
    try:
        with destination, staged.open("rb") as source:
            shutil.copyfileobj(source, destination)
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def _publish(staged, folder, stem):
    """Claim an unused filename even if another writer is using the same folder."""
    number = 1
    while True:
        suffix = "" if number == 1 else f" ({number})"
        target = folder / f"{stem}{suffix}.docx"
        try:
            _create(staged, target)
            return target
        except FileExistsError:
            number += 1


def convert_files(sources, folder, should_cancel, notify):
    """Run all PDF work on a single worker. Forward updates over the pipe."""
    for index, source in enumerate(sources):
        if should_cancel():
            return
        notify(Update(index, "Reading PDF"))

        def progress(page, total):
            notify(Update(index, f"Page {page} of {total}"))

        try:
            with TemporaryDirectory(dir=folder) as directory:
                staged = Path(directory) / "converted.docx"
                with Converter(source) as pdf:
                    pdf.convert(staged, on_progress=progress, should_cancel=should_cancel)
                if should_cancel():
                    raise ConversionCancelled()
                output = _publish(staged, folder, source.stem)
        except ConversionCancelled:
            notify(Update(index, "Cancelled"))
            return
        except Exception as exc:
            notify(Update(index, "Failed", str(exc) or type(exc).__name__))
        else:
            notify(Update(index, output.name, output=output))


def _worker(sources, folder, connection):
    # A pending cancel message (or the parent closing its end) stays readable.
    with connection:
        convert_files(sources, folder, connection.poll, connection.send)


class Batch:
    """Run MuPDF and Python garbage collection independently of the Tk interpreter."""

    def __init__(self, sources, folder):
        context = get_context("spawn")
        self.stopping = False
        self.reader, child = context.Pipe()
        with child:
            self.process = context.Process(target=_worker, args=(sources, folder, child))
            try:
                self.process.start()
            except BaseException:
                self.reader.close()
                raise

    def cancel(self):
        if not self.stopping:
            self.stopping = True
            try:
                self.reader.send_bytes(b"cancel")
            except OSError:
                pass  # The child finished while the request was in flight.

    def poll(self, update):
        """Drain a bounded number of updates per tick. Return True once joined."""
        alive = self.process.is_alive()
        try:
            for _ in range(100):
                if not self.reader.poll():
                    break
                update(self.reader.recv())
            else:
                return False
        except (EOFError, OSError):
            pass  # Normal end of stream, or an interrupted worker.
        if alive:
            return False
        self.process.join()
        self.process.close()
        self.reader.close()
        return True
