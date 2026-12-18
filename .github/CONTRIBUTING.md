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
a wheel from the source archive and installs that wheel on Python 3.10–3.14.
Each installation must pass the conversion tests, an 80% coverage floor,
dependency checks and a command-line conversion.

Run `make visual` with LibreOffice installed on Linux or macOS. The weekly
workflow renders single-page examples back to PDF and compares them with
the originals. Inspect the rendered files and difference images when a
comparison fails. Rotation and bullet spacing have known upstream misses.
The tests preserve the original targets and fail on drops below the recorded
baseline. Record the renderer, fonts and reason for changes to these scores.

## Releases

1. Open **Actions → Version bump and release** on `main`. Choose a patch,
   minor or major bump. Leave **dry run** checked to test the candidate.
2. Inspect the checks and download the `distributions` artifact. It contains
   the wheel, source archive and SHA-256 checksums.
3. Run again with dry run unchecked to prepare a GitHub draft. Check the
   target commit, version, assets and generated notes before publishing.

The workflow calculates the next version with the same tag action used by
Transmute. It restores the upstream v0.5.13 tag locally for the initial bump.
Only the draft job can write to the repository. A dry run creates no remote
tags or releases. There is no PyPI upload step.

For a future PyPI release, configure a trusted publisher for the
`transmute-pdf2docx` project and add a separate publishing job after reviewing
the first release. Preserve the tested artifacts when publishing.
