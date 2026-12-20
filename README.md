# pdf2docx

[![Test and build](https://github.com/transmute-app/pdf2docx/actions/workflows/test.yml/badge.svg)](https://github.com/transmute-app/pdf2docx/actions/workflows/test.yml)
[![Visual regression tests](https://github.com/transmute-app/pdf2docx/actions/workflows/visual.yml/badge.svg)](https://github.com/transmute-app/pdf2docx/actions/workflows/visual.yml)

Convert text, images and tables in a PDF into an editable Word document.
[Read the guide and compare a sample PDF and DOCX](https://pdf2docx.transmute.sh/).

This community fork builds on [ArtifexSoftware/pdf2docx 0.5.13](https://github.com/ArtifexSoftware/pdf2docx/tree/v0.5.13).
[Transmute](https://github.com/transmute-app/transmute) maintains the fork independently.
It uses the current PyMuPDF import and adds an opt-in conversion mode for large files.

## Install

Use Python 3.10 or newer in a fresh virtual environment. The distribution
is called **transmute-pdf2docx**. It shares the Python module and command
name with upstream, so install only one distribution per environment.

```sh
python -m pip install git+https://github.com/transmute-app/pdf2docx.git@main
pdf2docx convert report.pdf report.docx
```

This installs the development branch. For reproducible builds, replace
`main` with a commit SHA or use a tested wheel from [GitHub Releases](https://github.com/transmute-app/pdf2docx/releases).

## Convert in Python

```python
from pdf2docx import Converter

with Converter("report.pdf") as converter:
    converter.convert("report.docx", raw_exceptions=True)
```

By default, a page error stops conversion before replacing the destination file.
For partial results, use `converter.convert("report.docx", ignore_page_error=True)`
without `raw_exceptions=True`. Use a fresh or truncated buffer for stream output.

To select specific pages, pass zero-based indexes such as `pages=[0, 2]`.
Ranges use an exclusive end, so `start=1, end=3` selects pages two and three.
An empty selection such as `pages=[]` or `end=0` raises `ConversionException`
during conversion and returns an empty list during table extraction.
To extract tables as nested lists, call `converter.extract_tables()`.

### Large documents

```sh
pdf2docx convert catalog.pdf catalog.docx --batch_size=10
```

```python
with Converter("catalog.pdf") as converter:
    converter.convert_batched("catalog.docx", batch_size=10)
```

Pass `start` and `end` or `pages=[0, 2]` to limit the conversion. Layout settings
such as `parse_stream_table=False` work here too. Batched conversion always
stops on a page error and cannot be combined with multiprocessing or debug mode.

This processes selected pages in document order, scans fonts once and stages unique images
on disk beside the destination. The Word document structure stays in memory.
Choose a smaller batch to retain fewer page layouts at once. The destination
is replaced only after the document saves successfully. This method requires
a filesystem path and leaves the parsed page collection unpopulated.

Both conversion methods accept an `on_progress` callback, for example
`on_progress=lambda done, total: print(f"{done}/{total}")`. It runs in the
calling process after each page render attempt. The final callback comes
before saving. Wait for the method to return before opening the DOCX.
Raising from the callback stops conversion.

PDF layout reconstruction is approximate. Fonts, rotation and complex tables
can affect the result. Scans need a text layer for editable text.

## Contributing

See the [contribution guide](.github/CONTRIBUTING.md) for tests and releases.
Please [report conversion issues](https://github.com/transmute-app/pdf2docx/issues)
with the smallest non-sensitive example that reproduces the problem.

The project retains the [MIT license](LICENSE) and original attribution.
Dependencies have their own licenses, including [PyMuPDF](https://github.com/pymupdf/PyMuPDF).
