"""Resolve relative input names once, even when directories change."""

from io import BytesIO

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter, parse


@pytest.fixture
def folders(tmp_path, monkeypatch):
    for label in ("original", "other"):
        folder = tmp_path / label
        folder.mkdir()
        with fitz.open() as pdf:
            pdf.new_page().insert_text((30, 90), f"Contents of {label}")
            pdf.save(folder / "paper.pdf")
    monkeypatch.chdir(tmp_path / "original")
    return tmp_path / "original", tmp_path / "other"


@pytest.mark.parametrize("mode", ["default", "direct", "restored", "workers"])
def test_implicit_path_always_beside_the_opened_pdf(folders, monkeypatch, mode):
    original, other = folders
    unrelated = other / "paper.docx"
    unrelated.write_bytes(b"keep me")
    with Converter("paper.pdf") as cv:
        assert cv.filename_pdf == "paper.pdf"
        monkeypatch.chdir(other)
        if mode in ("default", "workers"):
            cv.convert(multi_processing=mode == "workers", cpu_count=1)
        else:
            cv.parse()
            if mode == "restored":
                cv.restore(cv.store())
            cv.make_docx()
    assert unrelated.read_bytes() == b"keep me"
    doc = Document(original / "paper.docx")
    assert "Contents of original" in [p.text for p in doc.paragraphs]


def test_workers_do_not_read_an_input_namesake(folders, monkeypatch):
    _, other = folders
    out = BytesIO()
    with Converter("paper.pdf") as cv:
        monkeypatch.chdir(other)
        cv.convert(out, multi_processing=True, cpu_count=1)
    assert "Contents of original" in [p.text for p in Document(out).paragraphs]


@pytest.mark.parametrize("mode", ["direct", "regular", "workers", "batch", "csv", "debug"])
def test_callback_does_not_redirect_relative_outputs(folders, monkeypatch, mode):
    original, other = folders
    names = ["export.csv"] if mode == "csv" else ["export.docx"]
    if mode == "debug":
        names.extend(["plots.pdf", "layout.json"])
    for name in names:
        (original / name).write_bytes(b"unrelated")

    def change_directory(*_):
        monkeypatch.chdir(original)
        return False

    with Converter("paper.pdf") as cv:
        monkeypatch.chdir(other)
        if mode == "direct":
            cv.parse()
            cv.make_docx("export.docx", on_progress=change_directory)
        elif mode == "csv":
            cv.export_tables_csv("export.csv", should_cancel=change_directory)
        elif mode == "debug":
            cv.debug_page(0, "export.docx", "plots.pdf", "layout.json", should_cancel=change_directory)
        elif mode == "batch":
            cv.convert_batched("export.docx", should_cancel=change_directory)
        else:
            cv.convert("export.docx", multi_processing=mode == "workers", cpu_count=1,
                       should_cancel=change_directory)
    for name in names:
        assert (original / name).read_bytes() == b"unrelated"
        assert (other / name).is_file()
    if mode != "csv":
        assert "Contents of original" in [p.text for p in Document(other / "export.docx").paragraphs]


@pytest.mark.parametrize("batch_size", [None, 1])
@pytest.mark.parametrize("explicit", [False, True])
def test_iterating_shortcut_pages_cannot_redirect_output(folders, monkeypatch, batch_size, explicit):
    original, other = folders
    target = "out.docx" if explicit else "paper.docx"
    (other / target).write_bytes(b"unrelated")

    def selected():
        monkeypatch.chdir(other)
        yield 0

    parse("paper.pdf", target if explicit else None, pages=selected(), batch_size=batch_size)
    assert (other / target).read_bytes() == b"unrelated"
    assert "Contents of original" in [p.text for p in Document(original / target).paragraphs]


def test_comparison_uses_the_requested_render(folders, monkeypatch):
    _, other = folders
    with Converter("paper.pdf") as cv:
        result = cv.compare("paper.pdf", should_cancel=lambda: monkeypatch.chdir(other))
    assert result["pages"][0]["ssim"] == pytest.approx(1.0)
