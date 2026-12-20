"""Parse independent page assignments in fresh processes, then render in the parent."""

import json
from multiprocessing import get_context
from multiprocessing.connection import wait
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from traceback import format_exc, format_exception_only
from typing import Iterable, TypeVar, cast

if sys.platform == "win32":
    from multiprocessing.connection import PipeConnection as _Reader
else:
    from multiprocessing.connection import Connection as _Reader

from .errors import ConversionException, checkpoint, wait_timeout
from .page.Page import Page
from .page.layout import restore_layout
from .page.running import find_running_text


def _chunks(indexes, requested):
    """Never allocate an idle worker or split the same page twice."""
    available = getattr(os, "process_cpu_count", os.cpu_count)() or 1
    count = min(len(indexes), available, requested or 8)
    if not count:
        return
    size, extra = divmod(len(indexes), count)
    start = 0
    for i in range(count):
        stop = start + size + (i < extra)
        yield indexes[start:stop]
        start = stop


def _parse_segment(source, password, indexes, settings, running, destination):
    from .converter import Converter

    with Converter(source, password) as converter:
        converter._authenticate()
        converter.pages.reset([Page(id=i, skip_parsing=False) for i in indexes])
        converter.pages.parse(converter.fitz_doc, running=running, finalize=True, **settings)
        data = converter.store()
        data["page_cnt"] = converter.page_count
        with destination.open("w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, separators=(",", ":"))


def _worker(sender, target, args):
    # Only status and exceptions travel over the pipe. Large layouts stay
    # in private files so they cannot block worker shutdown.
    with sender:
        try:
            target(*args)
        except Exception as exc:
            # A native exception can serialize successfully but require
            # additional constructor arguments when rebuilt in the parent.
            # Send its plain-text description separately so it survives both
            # an encoding failure here and a decoding failure at the receiver.
            details = format_exc()
            summary = "".join(format_exception_only(type(exc), exc)).strip()
            try:
                sender.send(exc)
            except Exception:
                sender.send(False)
            sender.send((summary, details))
        else:
            sender.send(None)


def _check_result(reader, pid):
    missing = f"PDF worker {pid} exited without returning a result"
    try:
        cause = reader.recv()
    except (EOFError, OSError) as exc:
        raise ConversionException(missing) from exc
    except MemoryError:
        raise
    except Exception:
        cause = False  # The exception class could not be reconstructed.
    if cause is None:
        return

    # The parent was only notified of the first message. A worker can stall
    # before sending the traceback. Keep checking limits while we wait for it.
    while True:
        timeout = wait_timeout()  # A timeout or a hook error is not a pipe failure.
        try:
            if reader.poll(timeout):
                summary, details = reader.recv()
                break
        except (EOFError, OSError) as exc:
            raise ConversionException(missing) from exc
    if not isinstance(cause, Exception):
        cause = ConversionException(summary)
    raise cause from RuntimeError(details)


_Handle = TypeVar("_Handle", int, _Reader)


def _ready(handles: Iterable[_Handle]) -> list[_Handle]:
    # wait() returns a subset of its input, either pipes or process sentinels.
    return cast(list[_Handle], wait(handles, timeout=wait_timeout()))


def _run_workers(jobs):
    # A Pool can replace a crashed worker and wait forever for its missing
    # result. A dedicated pipe delivers EOF even if native code exits abruptly.
    context = get_context("spawn")
    processes = []
    pending = {}
    try:
        for target, args in jobs:
            checkpoint()
            reader, writer = context.Pipe(duplex=False)
            process = context.Process(target=_worker, args=(writer, target, args))
            pending[reader] = process
            with writer:
                process.start()
            processes.append(process)

        while pending:
            for reader in _ready(pending):
                process = pending.pop(reader)
                with reader:
                    _check_result(reader, process.pid)

        # A worker may still be finalizing after it closes its pipe.
        exiting = {process.sentinel: process for process in processes}
        while exiting:
            for sentinel in _ready(exiting):
                process = exiting.pop(sentinel)
                process.join()
                if process.exitcode:
                    raise ConversionException(
                        f"PDF worker {process.pid} exited with status {process.exitcode}"
                    )
    finally:
        for reader in pending:
            reader.close()
        for process in processes:
            if process.is_alive():
                process.kill()
        for process in processes:
            process.join()
            process.close()


def parse_in_workers(converter, indexes, settings):
    if settings["debug"]:
        raise ValueError("Debug mode cannot run with multiprocessing")
    converter._check_worker_source()
    document = converter.fitz_doc
    # Serializing an edited PDF can clear is_dirty without changing the
    # original bytes or path that a worker would reopen.
    if (document.is_dirty or converter.page_count != converter._source_page_count
            or document.version_count != converter._source_version):
        # Reopening a path or the original bytes would silently discard edits.
        # Keep the live document and avoid saving it or resetting its dirty flag.
        converter._parse_for_output(0, None, indexes, settings)
        return
    with TemporaryDirectory(prefix="pdf2docx-") as folder:
        scratch = Path(folder)
        # A relative name could now refer to a different PDF. Spawned
        # workers inherit the current directory at process creation.
        source = converter._source_path
        if converter.fitz_doc.stream is not None:
            # Share one private copy, preserving password protection and
            # avoiding a separate pickle of the PDF for each worker.
            source = scratch / "input.pdf"
            source.write_bytes(converter.fitz_doc.stream)
        running = find_running_text(converter.fitz_doc, indexes, settings)
        jobs, paths = [], []
        for i, segment in enumerate(_chunks(indexes, settings["cpu_count"])):
            path = scratch / f"pages-{i}.json"
            paths.append(path)
            labels = {idx: running[idx] for idx in segment if idx in running}
            jobs.append((_parse_segment, (source, converter.password, segment, settings, labels, path)))
        _run_workers(jobs)
        converter._check_worker_source()

        def results():
            for path in paths:
                checkpoint()
                with path.open(encoding="utf-8") as stream:
                    yield json.load(stream)

        pages = restore_layout(results(), converter.page_count, selected=indexes)
        converter.pages.reset(pages)
