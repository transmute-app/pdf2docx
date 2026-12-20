"""Exercise the public API with generated, redistributable PDF inputs."""

from contextlib import closing
from io import BytesIO
import subprocess
import sys
from zipfile import ZipFile

from docx import Document
import pymupdf
import pytest

from pdf2docx import Converter
from pdf2docx.converter import ConversionException
from pdf2docx.page.Page import Page


@pytest.fixture
def report():
    with pymupdf.open() as pdf:
        pdf.new_page(width=400, height=700)
        for number, color in enumerate((45, 100, 45, 200), 2):
            page = pdf.new_page(width=400 if number % 2 else 600, height=700)
            page.insert_text((40, 40), f"Report page {number}")
            image = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 120, 100), False)
            image.clear_with(color)
            page.insert_image((40, 100, 160, 200), stream=image.tobytes("png"))
        return pdf.tobytes()


@pytest.mark.parametrize("selection", [{"pages": []}, {"end": 0}, {"start": 3, "end": 3}])
def test_empty_selection(report, tmp_path, selection):
    output = tmp_path / "existing.docx"
    output.write_bytes(b"unchanged")
    with closing(Converter(stream=report)) as converter:
        with pytest.raises(ConversionException, match="No parsed pages"):
            converter.convert(output, **selection)
        assert converter.extract_tables(**selection) == []
        assert not any(page.finalized for page in converter.pages)
    assert output.read_bytes() == b"unchanged"


def test_empty_worker_range(report, tmp_path):
    source = tmp_path / "input.pdf"
    source.write_bytes(report)
    output = tmp_path / "empty.docx"
    with closing(Converter(str(source))) as converter:
        with pytest.raises(ConversionException, match="No parsed pages"):
            converter.convert(output, end=0, multi_processing=True, cpu_count=1)
    assert not output.exists()


def test_import_without_legacy_module():
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; sys.modules['fitz'] = None; import pdf2docx",
        ],
        check=True,
    )


def test_leading_blank_page(report):
    output = BytesIO()
    with closing(Converter(stream=report)) as converter:
        converter.convert(output, raw_exceptions=True)
    assert [s.page_width.pt for s in Document(output).sections] == [400, 600, 400, 600, 400]


def test_selected_pages_in_memory(report):
    output = BytesIO()
    with closing(Converter(stream=report)) as converter:
        converter.convert(output, pages=[1, 3], raw_exceptions=True)
    assert [p.text for p in Document(output).paragraphs if p.text] == [
        "Report page 2",
        "Report page 4",
    ]


def test_stream_layout_round_trip(report, tmp_path):
    layout = tmp_path / "layout.json"
    with closing(Converter(stream=report)) as converter:
        converter.convert(BytesIO(), pages=[1], raw_exceptions=True)
        assert converter.store()["filename"] == ""
        converter.serialize(layout)

    output = BytesIO()
    with closing(Converter(stream=report)) as restored:
        restored.deserialize(layout)
        assert len(restored.pages) == 5
        restored.make_docx(output, **restored.default_settings)
    assert "Report page 2" in [p.text for p in Document(output).paragraphs]


def test_batches_preserve_pages_and_share_images(report, tmp_path, monkeypatch):
    scans = []
    get_fonts = pymupdf.Page.get_fonts

    def count_fonts(page, *args, **kwargs):
        scans.append(page.number)
        return get_fonts(page, *args, **kwargs)

    monkeypatch.setattr(pymupdf.Page, "get_fonts", count_fonts)
    output = tmp_path / "report.docx"
    with closing(Converter(stream=report)) as converter:
        converter.convert_batched(output, batch_size=2)
        assert not converter.pages

    assert scans == list(range(5))
    doc = Document(output)
    assert [s.page_width.pt for s in doc.sections] == [400, 600, 400, 600, 400]
    assert [p.text for p in doc.paragraphs if p.text] == [
        f"Report page {n}" for n in range(2, 6)
    ]
    assert len(doc.inline_shapes) == 4
    with ZipFile(output) as package:
        assert package.testzip() is None
        assert len([n for n in package.namelist() if n.startswith("word/media/")]) == 3
    assert list(tmp_path.iterdir()) == [output]


@pytest.mark.parametrize("mode", ["regular", "workers", "batched"])
def test_render_progress(report, tmp_path, mode):
    source = tmp_path / "report.pdf"
    source.write_bytes(report)
    output = tmp_path / "report.docx"
    events = []

    def record(done, total):
        assert not output.exists()
        events.append((done, total))

    with Converter(str(source)) as converter:
        if mode == "batched":
            converter.convert_batched(output, batch_size=2, on_progress=record)
            assert events == [(i, 5) for i in range(1, 6)]
        else:
            converter.convert(output, start=1, end=3, multi_processing=mode == "workers",
                              cpu_count=1, on_progress=record)
            assert events == [(1, 2), (2, 2)]
    assert output.exists()


@pytest.mark.parametrize("batched", [False, True])
def test_callback_can_abort(report, tmp_path, batched):
    def stop(done, total):
        raise RuntimeError("cancelled")

    with Converter(stream=report) as converter:
        convert = converter.convert_batched if batched else converter.convert
        with pytest.raises(RuntimeError, match="cancelled"):
            convert(tmp_path / "report.docx", on_progress=stop)
    assert not list(tmp_path.iterdir())


def test_converter_context(report):
    with Converter(stream=report) as converter:
        assert not converter.fitz_doc.is_closed
    assert converter.fitz_doc.is_closed
    converter.close()

    with pytest.raises(RuntimeError, match="conversion interrupted"):
        with Converter(stream=report) as interrupted:
            raise RuntimeError("conversion interrupted")
    assert interrupted.fitz_doc.is_closed


@pytest.mark.parametrize("batched", [False, True])
def test_failed_render_preserves_existing_document(report, tmp_path, monkeypatch, batched):
    output = tmp_path / "existing.docx"
    output.write_bytes(b"previous conversion")
    render = Page.make_docx

    def fail_on_third_page(page, document):
        if page.id == 2:
            if batched:
                assert list(tmp_path.rglob("image1.png"))
            raise RuntimeError("render error")
        render(page, document)

    monkeypatch.setattr(Page, "make_docx", fail_on_third_page)
    with closing(Converter(stream=report)) as converter:
        if batched:
            with pytest.raises(RuntimeError, match="render error"):
                converter.convert_batched(output, batch_size=2)
        else:
            with pytest.raises(ConversionException, match="render error"):
                converter.convert(output)
    assert output.read_bytes() == b"previous conversion"
    assert list(tmp_path.iterdir()) == [output]


@pytest.mark.parametrize("implicit", [True, False])
def test_save_failure_preserves_output(report, tmp_path, monkeypatch, implicit):
    source = tmp_path / "source.pdf"
    source.write_bytes(report)
    output = source.with_suffix(".docx")
    output.write_bytes(b"original")

    def fail_save(document, path):
        with open(path, "wb") as partial:
            partial.write(b"partial")
        raise OSError("disk full")

    monkeypatch.setattr("docx.document.Document.save", fail_save)
    with closing(Converter(str(source))) as converter:
        with pytest.raises(OSError, match="disk full"):
            converter.convert(None if implicit else output)
    assert output.read_bytes() == b"original"
    assert set(tmp_path.iterdir()) == {source, output}


@pytest.mark.parametrize("size", [0, -1, 1.5, True])
def test_invalid_batch_size(report, tmp_path, size):
    with closing(Converter(stream=report)) as converter:
        with pytest.raises(ValueError, match="batch_size"):
            converter.convert_batched(tmp_path / "output.docx", batch_size=size)
    assert not list(tmp_path.iterdir())


def test_private_worker_files(report, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    unrelated = tmp_path / "pages-0.json"
    unrelated.write_text("user data")
    source = tmp_path / "input.pdf"
    source.write_bytes(report)
    output = tmp_path / "result.docx"
    with closing(Converter(str(source))) as converter:
        converter.convert(output, start=1, end=3, multi_processing=True,
                          cpu_count=2, raw_exceptions=True)
    assert unrelated.read_text() == "user data"
    assert set(tmp_path.iterdir()) == {source, output, unrelated}
    assert [p.text for p in Document(output).paragraphs if p.text] == [
        "Report page 2", "Report page 3"
    ]


def test_password_and_source_protection(tmp_path):
    source = tmp_path / "source.pdf"
    output = tmp_path / "result.docx"
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((40, 40), "Private")
        pdf.save(
            source,
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            user_pw="test",
            owner_pw="owner",
        )
    original = source.read_bytes()
    for password in (None, "wrong"):
        with closing(Converter(str(source), password)) as converter:
            with pytest.raises(ConversionException, match="password"):
                converter.convert_batched(output)
        assert not output.exists()
    with closing(Converter(str(source), "test")) as converter:
        with pytest.raises(ValueError, match="source PDF"):
            converter.convert_batched(source)
        converter.convert_batched(output)
    assert source.read_bytes() == original
    assert "Private" in [p.text for p in Document(output).paragraphs]


@pytest.mark.parametrize("batched", [False, True])
def test_output_aliases_source(report, tmp_path, batched):
    source = tmp_path / "source.pdf"
    source.write_bytes(report)
    alias = tmp_path / "alias.docx"
    alias.hardlink_to(source)
    with closing(Converter(str(source))) as converter:
        convert = converter.convert_batched if batched else converter.convert
        for output in (source, str(source), alias):
            with pytest.raises(ValueError, match="source PDF"):
                convert(output)
            assert source.read_bytes() == report


def test_diagnostic_paths_cannot_overwrite_input_or_each_other(report, tmp_path):
    source = tmp_path / "report.pdf"
    source.write_bytes(report)
    with Converter(source) as converter:
        with pytest.raises(ValueError, match="source PDF"):
            converter.serialize(source)
        with pytest.raises(ValueError, match="source PDF"):
            converter.debug_page(1, debug_pdf=source)
        with pytest.raises(ValueError, match="different file"):
            converter.debug_page(1, layout_file=source.with_suffix(".docx"))
    assert source.read_bytes() == report
    assert list(tmp_path.iterdir()) == [source]


def test_protect_existing_stream_data(report):
    source = BytesIO(report)
    source.seek(0, 2)
    output = BytesIO(b"previous document")
    with Converter(stream=source) as converter:
        with pytest.raises(ValueError, match="source PDF"):
            converter.convert(source, pages=[1])
        with pytest.raises(ValueError, match="fresh DOCX"):
            converter.make_docx(output)
    assert source.getvalue() == report
    assert output.tell() == 0
    assert output.getvalue() == b"previous document"


@pytest.mark.parametrize("selection", [
    {"start": 1, "end": 4},
    {"pages": [3, -4, 2, 2], "end": 0},
])
def test_selected_batches(report, tmp_path, selection, monkeypatch):
    events = []
    output = tmp_path / "selected.docx"
    original = Page.parse

    def check_setting(page, **settings):
        assert settings["parse_stream_table"] is False
        return original(page, **settings)

    monkeypatch.setattr(Page, "parse", check_setting)
    with Converter(stream=report) as converter:
        converter.convert_batched(
            output, batch_size=2, parse_stream_table=False,
            on_progress=lambda done, total: events.append((done, total)), **selection,
        )
    assert events == [(1, 3), (2, 3), (3, 3)]
    assert [p.text for p in Document(output).paragraphs if p.text] == [
        "Report page 2", "Report page 3", "Report page 4",
    ]


@pytest.mark.parametrize(("options", "error"), [
    ({"pages": []}, ConversionException),
    ({"end": 0}, ConversionException),
    ({"pages": [5]}, IndexError),
    ({"multi_processing": True}, ValueError),
    ({"debug": True}, ValueError),
    ({"bad_option": True}, TypeError),
])
def test_batch_selection_errors(report, tmp_path, options, error):
    with Converter(stream=report) as converter, pytest.raises(error):
        converter.convert_batched(tmp_path / "invalid.docx", **options)
    assert not list(tmp_path.iterdir())
