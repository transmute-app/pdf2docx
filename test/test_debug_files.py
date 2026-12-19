"""Debug documents, plots and layouts must not overwrite each other or the PDF."""

from io import BytesIO
import json
from pathlib import Path

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter, ConversionCancelled
from pdf2docx.main import PDF2DOCX


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "report.pdf"
    with fitz.open() as pdf:
        pdf.new_page(width=320, height=240)
        page = pdf.new_page(width=350, height=260)
        page.draw_rect((30, 35, 210, 121), fill=(.9, .95, 1))
        page.insert_text((52, 69), "Selected page")
        page.draw_circle((260, 160), 30)
        pdf.save(path)
    return path


def check_files(word, plots, layout):
    assert "Selected page" in Document(word).element.body.xpath(".//w:t/text()")
    with fitz.open(plots) as doc:
        titles = [page.get_text().strip() for page in doc]
        assert titles == ["Source Paths", "Source Text Blocks", "Cleaned Shapes", "Final Layout"]
        assert all(page.rect.width == 350 for page in doc)
    snapshot = json.loads(layout.read_text(encoding="utf-8"))
    assert snapshot["page_cnt"] == 2
    assert [p["id"] for p in snapshot["pages"]] == [1]


@pytest.mark.parametrize("mode", ["paths", "memory", "command"])
def test_saves_one_complete_debug_pdf_beside_source(source, tmp_path, mode, monkeypatch):
    monkeypatch.chdir(tmp_path.parent)
    word = source.with_suffix(".docx")
    saved = []
    save = fitz.Document.save

    def record(self, *args, **kwargs):
        saved.append(self)
        return save(self, *args, **kwargs)

    monkeypatch.setattr(fitz.Document, "save", record)
    if mode == "command":
        PDF2DOCX.debug(source, page=2, zero_based_index=False)
    elif mode == "paths":
        with Converter(source) as converter:
            converter.debug_page(-1)
            assert not converter.fitz_doc.is_closed
    else:
        with Converter(stream=source.read_bytes()) as converter:
            converter.debug_page(1, word)
    assert len(saved) == 1 and saved[0].is_closed
    check_files(word, tmp_path / "debug_report.pdf", tmp_path / "layout.json")


def test_all_streams_require_explicit_diagnostic_paths(source, tmp_path):
    word = BytesIO()
    plots, layout = tmp_path / "detail.pdf", tmp_path / "page.json"
    with Converter(stream=source.read_bytes()) as converter:
        with pytest.raises(ValueError, match="Word output"):
            converter.debug_page(1)
        with pytest.raises(ValueError, match="debug_pdf and layout_file"):
            converter.debug_page(1, word)
        with pytest.raises(TypeError, match="writable binary stream"):
            converter.debug_page(1, True, plots, layout)
        assert not word.getvalue()
        converter.debug_page(1, word, plots, layout, should_cancel=lambda: word.tell() > 0)
    assert not word.closed
    check_files(word, plots, layout)


def test_blank_page_has_a_diagnostic_instead_of_an_empty_file(source, tmp_path):
    with Converter(source) as converter:
        converter.debug_page(0)
    with fitz.open(tmp_path / "debug_report.pdf") as plots:
        assert len(plots) == 1
        assert plots[0].get_text().strip() == "Empty page"
        assert tuple(plots[0].rect) == (0, 0, 320, 240)


@pytest.mark.parametrize("pair", ["word-source", "plot-source", "layout-source",
                                  "plot-word", "layout-word", "layout-plot"])
def test_output_aliases_fail_before_parsing(source, tmp_path, pair):
    paths = {"word": source.with_suffix(".docx"), "plot": tmp_path / "plots.pdf",
             "layout": tmp_path / "data.json", "source": source}
    original = source.read_bytes()
    first, second = pair.split("-")
    paths[first] = paths[second]
    with Converter(source) as converter:
        with pytest.raises(ValueError, match="different file|source PDF"):
            converter.debug_page(1, paths["word"], paths["plot"], paths["layout"])
        assert not converter.pages
    assert list(tmp_path.iterdir()) == [source]
    assert source.read_bytes() == original


@pytest.mark.parametrize("stage", ["pdf", "json", "callback", "page", "workers"])
def test_debug_failure_preserves_all_existing_files(source, tmp_path, stage, monkeypatch):
    targets = [tmp_path / name for name in ("word.docx", "plot.pdf", "layout.json")]
    for path in targets:
        path.write_bytes(b"previous")
    original = source.read_bytes()
    plots = []
    progress = []

    def fail(self, filename, *args, **kwargs):
        if stage == "pdf":
            plots.append(self)
        Path(filename).write_bytes(b"partial")
        raise OSError("disk full")

    with Converter(source) as converter:
        if stage == "pdf":
            monkeypatch.setattr(fitz.Document, "save", fail)
        if stage == "json":
            monkeypatch.setattr(Converter, "_write_layout", fail)
        expected = {"callback": ConversionCancelled, "page": IndexError, "workers": ValueError}
        with pytest.raises(expected.get(stage, OSError)):
            converter.debug_page(
                2 if stage == "page" else 1, *targets, multi_processing=stage == "workers",
                on_progress=lambda i, n: progress.append((i, n)),
                should_cancel=lambda: stage == "callback" and bool(progress),
            )
        assert not converter.fitz_doc.is_closed
    if stage == "pdf":
        assert len(plots) == 1 and plots[0].is_closed
    assert set(tmp_path.iterdir()) == {source, *targets}
    assert all(p.read_bytes() == b"previous" for p in targets)
    assert source.read_bytes() == original
