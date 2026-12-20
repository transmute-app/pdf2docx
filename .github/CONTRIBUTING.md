# Contributing to pdf2docx

Start a branch from `main`. Include a regression test for conversion fixes.
Small generated PDFs are ideal. Only contribute files you can share publicly.
If the behavior depends on an installed font or application, include its version.

## Local checks

```sh
python3 -m venv .venv
source .venv/bin/activate
make install
make check
```

Run `make lint`, `make test` or `make build` to check one step. CI builds
a wheel from the source archive and installs that wheel on Python 3.10–3.15.
Each installation must pass the conversion tests, a 93% line coverage floor,
dependency checks and a command-line conversion. A second Python 3.10 job
pins each runtime dependency to its declared minimum. Keep one simple
``package>=version`` requirement per line in `requirements.txt`.

The Linux Python 3.13 job also drives the desktop converter on a virtual display.
With these additional tests, CI requires 96% line coverage.
With Tk and Xvfb installed, run
`PDF2DOCX_TEST_TK=1 xvfb-run -a python -m pytest test/test_gui_window.py`.
The batch and startup tests run on every platform without a display.

When changing the public Python API, keep the declarations in
`pdf2docx/*.pyi`, `pdf2docx/page/Pages.pyi` and `pdf2docx/api_types.py` in sync.
The Linux Python 3.13 job checks the installed wheel with mypy and stubtest.
Run `python -m mypy --strict --python-version 3.10 tools/check_types.py` with
mypy installed to check the sample client locally.

The OCR integration tests use Tesseract with the English language model.
Install `tesseract-ocr` and `tesseract-ocr-eng` on Ubuntu. Run
`PDF2DOCX_TEST_OCR=1 python -m pytest test/test_scan_ocr.py` to require
the model as in the Python 3.13 Linux wheel job. Otherwise, tests that
require recognition skip when the model is unavailable.

Run `make visual` with LibreOffice on Linux or macOS. The Ubuntu CI runner
uses `fonts-liberation`, `fonts-crosextra-carlito` and `fonts-crosextra-caladea`.
Carlito and Caladea provide compatible metrics for Calibri and Cambria.

The visual workflow runs weekly and on pull requests affecting conversion.
It checks every page of every sample, including the dense papers. Each file
must retain its page count and meet its mean and worst-page similarity
targets. For multipage files, at least 95% of letters and digits must survive
on each page, counted by frequency after Unicode normalization. This check
ignores reading order. For the rasterized bar chart, the checker also counts
the labels in its Word description. Inspect the rendered files and absolute
difference images when a comparison fails. Record the renderer, fonts and
reason for changes to the targets or per-document options in `test/test.py`.

Every sample must also survive a JSON round trip. The test restores the
layout in a fresh converter, checks that the input data remains intact and
compares every file under `word/` byte for byte, including media and links.

The visual job also validates the generated `word/document.xml` parts against the
[ECMA-376 Transitional schemas](https://ecma-international.org/publications-and-standards/standards/ecma-376/).
To run this locally, use a **fresh temporary directory** for pytest. Pytest
deletes any existing contents of `--basetemp` before collecting results.

```sh
work=$(mktemp -d)
python -m pytest -m visual --basetemp="$work/rendered"
python tools/validate_docx.py --cache "$work/schemas" "$work/rendered"
```

The checker also accepts a single DOCX file. It downloads two checksum-verified
schema files from Ecma and W3C on first use. Reuse the same cache for offline runs.
The main document, headers and footers are validated. Keep the visual and content tests for
layout, media and readability.

## Website

The [guide](https://pdf2docx.transmute.sh/) lives in `site/`. With the project
dependencies, LibreOffice and English Tesseract data installed, run the following
from the repository root.

```sh
python -m tools.build_site
python -m tools.check_guide
python -m http.server --directory build/site
```

The builder converts a generated report and renders both files for the preview.
It checks relative links, section IDs and Python syntax, then versions linked
assets using a content digest so cached copies refresh after a change.
The example checker runs each Python and CLI example in its own temporary
directory, skips installation commands and checks the generated files.
It executes the code in your checkout. Review changes before running it locally.
The Documentation workflow also checks examples on converter pull requests.
GitHub Pages deploys on site changes merged into main. Run the Documentation
workflow on main to refresh the example after converter changes.

## Releases

1. Open **Actions → Version bump and release** on `main`. Choose a patch,
   minor or major bump. Leave **dry run** checked to test the candidate.
2. Inspect the checks and download the `distributions` artifact. It contains
   the wheel, source archive and SHA-256 checksums. The dry run also stages
   the two verified packages as `pypi-packages`. It creates no remote tags,
   GitHub releases or PyPI uploads.
3. Run again with dry run unchecked to prepare a GitHub draft. Check the
   target commit, version, assets and generated notes.
4. **Publishing the stable GitHub release also publishes to PyPI.** Publish
   the draft in the GitHub UI when ready. Check the new workflow run and
   the [PyPI project](https://pypi.org/project/transmute-pdf2docx/).

The workflow calculates the next version with the same tag action used by
Transmute. It restores the upstream v0.5.13 tag locally for the initial bump.
Only the draft job can write to the repository.

The release event uses the attached wheel and source archive without rebuilding.
Both filenames must match the stable tag (`vX.Y.Z`) and both digests must
match the attached `SHA256SUMS`. Prereleases do not upload. Only the publish
job can request the OIDC token. Its PyPI trusted publisher uses
`transmute-app/pdf2docx`, workflow `release.yml` and environment `pypi`.
