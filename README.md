# pdf2docx

[![Test and build](https://github.com/transmute-app/pdf2docx/actions/workflows/test.yml/badge.svg)](https://github.com/transmute-app/pdf2docx/actions/workflows/test.yml)
[![Visual regression tests](https://github.com/transmute-app/pdf2docx/actions/workflows/visual.yml/badge.svg)](https://github.com/transmute-app/pdf2docx/actions/workflows/visual.yml)

Convert text, images and tables in a PDF into an editable Word document.
[Read the guide and compare a sample PDF and DOCX](https://pdf2docx.transmute.sh/).

[Python and command-line reference](https://pdf2docx.transmute.sh/reference/) · [Image settings](https://pdf2docx.transmute.sh/reference/#images) · [Troubleshooting](https://pdf2docx.transmute.sh/reference/#troubleshooting)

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

If the command is missing from your shell, run `python -m pdf2docx convert report.pdf report.docx`.
Use `python -m pdf2docx --version` to check the installed distribution and
`python -m pdf2docx convert --help` for command options.
Use `pdf2docx gui` to choose files in a desktop window with Tk.

## Convert in Python

```python
from pdf2docx import Converter

with Converter("report.pdf") as converter:
    converter.convert("report.docx")
```

To select specific pages, pass zero-based indexes such as `pages=[0, 2]`.
Ranges use an exclusive end, so `start=1, end=3` selects pages two and three.
An empty selection such as `pages=[]` or `end=0` raises `ConversionException`
during conversion and returns an empty list during table extraction.
To extract ruled tables as nested lists, call `converter.extract_tables()`.
For [tables without grid lines](https://pdf2docx.transmute.sh/reference/#borderless),
try `converter.extract_tables(extract_stream_table=True)`.

On the development branch, run `pdf2docx inspect report.pdf` or call
`converter.inspect()` to check for scanned pages and hidden text before
conversion. The [page report](https://pdf2docx.transmute.sh/reference/#inspection)
includes fonts and character counts. Use `converter.page_count` for the total.

To review the result, export the Word file as a PDF in your reader and run
`pdf2docx compare report.pdf rendered.pdf`. The [comparison report](https://pdf2docx.transmute.sh/reference/#compare)
pairs pages in order and checks visual similarity and text counts.

The development wheel includes [type hints for Python clients](https://pdf2docx.transmute.sh/reference/#types).
Use `pdf2docx.api_types.ConversionSettings` with `convert()` and `ParseSettings`
with `Converter.parse()`. Pass Word options such as `page_bookmarks=True`
to `make_docx()` when rendering a saved layout.

On `main`, `default_settings` lists 32 public options. Existing calls can
still pass the old layout thresholds and `debug` flag. Nondefault values
for those keys or options ignored by a step emit a `DeprecationWarning`.
See the [migration notes](https://pdf2docx.transmute.sh/reference/#settings-migration)
before reading keys from the defaults dictionary.

### CSV export on the development branch

```sh
pdf2docx table report.pdf --csv=report.csv
```

In Python, `converter.export_tables_csv("report.csv", pages=[0])` returns
the number of tables written. A blank row separates tables. The UTF-8 file
is empty if no tables are found. The exporter prefixes formula-like cells
with an apostrophe. Use `extract_tables()` for raw values and import data
from unfamiliar PDFs as text in your spreadsheet application.
[Download the sample CSV](https://pdf2docx.transmute.sh/report.csv).

For an editable Word file containing only ruled tables, run
`pdf2docx convert report.pdf tables.docx --tables_only` or pass
`tables_only=True` to `convert()`. If no matching tables are found,
the destination is left untouched.
[Compare the input and output](https://pdf2docx.transmute.sh/reference/#tables-only).

To combine matching ruled tables across consecutive pages, use
`join_tables=True` in `extract_tables()` or `export_tables_csv()`.
With `include_metadata=True`, joined results include the source pages,
bounds and row ranges under `parts`. During conversion, the same option
creates one editable Word table on compatible single-column pages.
Word can repaginate these rows as you edit.
[Try the two-page example](https://pdf2docx.transmute.sh/reference/#tables).

### Errors on the development branch

**Breaking change from 0.6.0.** Conversion now stops on the first page
failure. The Python shortcut `parse()` also raises instead of logging a
failure and returning normally. Catch `pdf2docx.ConversionException` for
page errors. Its message includes the one-based page number and its
`__cause__` holds the original exception. Pass `raw_exceptions=True` to
receive that exception directly. File and resource errors still propagate.

For partial results from regular conversion or table extraction, explicitly
set `ignore_page_error=True` and inspect `converter.skipped_pages` for the
zero-based indexes of skipped pages. Raw exceptions and debug mode take
precedence. Batched conversion always stops on a page error.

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
is replaced only after the document saves successfully. The parsed page
collection stays empty.

On the development branch, try `clear_mupdf_cache=True` with
`convert_batched()` to release cached images and fonts after each batch.
This affects other documents in the same process and can slow conversion.
The CLI equivalent is `--batch_size=10 --clear_mupdf_cache=True`.

On the development branch, you can also pass a writable binary stream
such as `io.BytesIO()` to `convert_batched()`. The converter stages images
and the completed DOCX in the system temporary directory, writes at the
current stream position and leaves it open. For all conversion modes, position
a seekable output at its end. To replace a previous DOCX, use a fresh buffer or
call `output.seek(0)` and `output.truncate()` first. A stream write error can leave
a partial copy. [See the stream example](https://pdf2docx.transmute.sh/reference/#memory).

Regular conversion and table extraction keep the finished layout, dropping
individual character boxes as each page finishes. Call `parse()` directly
if you need character geometry. Use `clear_layout()` to drop the converter’s
references to the parsed pages and skipped indexes without closing the PDF.

Both conversion methods accept an `on_progress` callback, for example
`on_progress=lambda done, total: print(f"{done}/{total}")`. It runs in the
calling process after each page render attempt. The final callback comes
before saving. Wait for the method to return before opening the DOCX.
Raising from the callback stops conversion.

Use `heading_styles="outline"` to apply Word heading styles to matching
PDF bookmarks. The printed title stays editable. Pass
`headers_footers="word"` to place repeated page labels in Word headers and
footers, or `"remove"` to omit them. Both options default to `"off"`.
See the [page selection, heading and margin examples](https://pdf2docx.transmute.sh/reference/#selection).

### Displayed equations on the development branch

If a fraction or matrix loses its layout, try `rasterize_equations=True`.
The converter can preserve isolated formulas as pictures while keeping nearby
prose editable. The pictures cannot be searched or edited as Word equations.
[Compare the sample fraction](https://pdf2docx.transmute.sh/reference/#equations).

### Image quality on the development branch

Compatible JPEG and PNG images retain their native resolution by default.
Quarter-turns use Word's rotation controls. Unsupported formats and transparent
images use PNG when needed. For a smaller document, set an image size limit
and optionally choose JPEG compression.

```python
from pdf2docx import Converter

with Converter("report.pdf") as converter:
    converter.convert("smaller.docx", image_max_dpi=150,
                      image_format="jpeg", image_jpeg_quality=80)
```

The CLI accepts the same options with `--`. Choose `image_format="preserve"`
(the default), `"jpeg"`, or `"png"`. JPEG quality ranges from 1 to 100
(default 95). PNG compression ranges from 0 to 9 (`image_png_compress_level=6`).
`image_max_dpi=0` keeps native dimensions. A positive value only downsamples.
The default `clip_image_res_ratio=4` renders vector graphics at 288 DPI.

On the development branch, use `ocr=1` to recognize image-only pages locally.
Install Tesseract and the language data first. The default language is English.
Use `ocr=2` to read an existing hidden text layer. The default `ocr=0` keeps
visible text and images. See the [scan example](https://pdf2docx.transmute.sh/reference/#scans)
for language settings and limitations.

The development branch also detects right-to-left paragraphs and applies
Word’s complex script fonts to Arabic and Hebrew. Try the
[bilingual example](https://pdf2docx.transmute.sh/reference/#troubleshooting).

PDF layout reconstruction is approximate. Fonts, rotation and complex tables
can affect the result. On the
development branch, set `font_substitutions={"Helvetica": "Arial"}` to
choose a font available to the recipient. The converter preserves small,
repeated reductions in letter spacing. If lines still wrap, try
`text_scale=0.98` to override automatic spacing and narrow editable text
by 2% at the same font size.
See the [pagination example](https://pdf2docx.transmute.sh/reference/#troubleshooting)
for adjusting the bottom margin as well.

## Contributing

See the [contribution guide](.github/CONTRIBUTING.md) for tests and releases.
Please [report conversion issues](https://github.com/transmute-app/pdf2docx/issues)
with the smallest non-sensitive example that reproduces the problem.

The project retains the [MIT license](LICENSE) and original attribution.
Dependencies have their own licenses, including [PyMuPDF](https://github.com/pymupdf/PyMuPDF).
