"""A saved layout is a complete snapshot for the source PDF."""

from io import BytesIO
import json

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter, workers
from pdf2docx.page.layout import restore_layout


@pytest.fixture
def source():
    with fitz.open() as pdf:
        for letter in "ABC":
            pdf.new_page().insert_text((50, 90), f"Page {letter}")
        return pdf.tobytes()


def _words(converter):
    out = BytesIO()
    converter.make_docx(out)
    return [p.text for p in Document(out).paragraphs if p.text]


def test_restore_replaces_selection_unless_explicitly_combined(source, tmp_path):
    layout = tmp_path / "page-b.json"
    with Converter(stream=source) as pdf:
        pdf.parse(pages=[1])
        pdf.serialize(layout)
        pdf.parse(pages=[2, 0])
        other = pdf.store()
        pdf.deserialize(layout)
        assert _words(pdf) == ["Page B"]
        pdf.restore(other, merge=True)
        assert _words(pdf) == ["Page A", "Page B", "Page C"]
        pdf.deserialize(layout, merge=True)
        assert _words(pdf) == ["Page A", "Page B", "Page C"]
        pdf.restore(other)
        assert _words(pdf) == ["Page A", "Page C"]


def test_skipped_and_successful_snapshots_replace_each_other(source):
    with Converter(stream=source) as pdf:
        pdf.parse(pages=[0, 1])
        layout = pdf.store()
        pdf.restore({"skipped": [1], "pages": []}, merge=True)
        assert pdf.skipped_pages == (1,)
        assert _words(pdf) == ["Page A"]
        pdf.restore(layout, merge=True)
        assert pdf.skipped_pages == ()
        assert _words(pdf) == ["Page A", "Page B"]


def test_empty_and_legacy_snapshots_can_be_loaded_after_close(source):
    with Converter(stream=source) as pdf:
        empty = pdf.store()
        pdf.parse(pages=[1])
        legacy = {"pages": pdf.store()["pages"]}
    pdf.restore(empty)
    assert not pdf.pages
    pdf.restore(legacy)
    assert len(pdf.pages) == 3
    assert _words(pdf) == ["Page B"]


@pytest.mark.parametrize("bad", [
    None, [], {}, {"pages": None}, {"pages": [42]}, {"pages": [{}]},
    {"pages": [], "skipped": "0"}, {"pages": [], "skipped": [1, 1]},
    {"pages": [], "skipped": [-1]}, {"pages": [], "skipped": [False]},
    {"pages": [], "page_cnt": True}, {"pages": [], "page_cnt": 4},
    {"pages": [], "page_cnt": 10**12}, {"pages": [], "page_cnt": -1},
])
def test_invalid_snapshot_does_not_replace_live_state(source, bad):
    with Converter(stream=source) as pdf:
        pdf.parse(pages=[2])
        before = pdf.store()
        with pytest.raises(ValueError):
            pdf.restore(bad)
        assert pdf.store() == before


@pytest.mark.parametrize("change", [
    {"id": -1}, {"id": 3}, {"id": True}, {"id": 1.0}, {"id": 0}, {"id": 2},
    {"width": "100"}, {"width": float("nan")}, {"height": float("inf")}, {"height": 0},
    {"margin": [1, 2]}, {"margin": [0, 0, -1, 3]}, {"floats": "image"},
    {"sections": None}, {"sections": [{"columns": [None]}]},
])
def test_bad_second_page_leaves_no_partial_restore(source, change):
    with Converter(stream=source) as pdf:
        pdf.parse(pages=[0, 1])
        layout = pdf.store()
        layout["skipped"] = [2]
        layout["pages"][1].update(change)
        pdf.parse(pages=[2])
        before = pdf.store()
        with pytest.raises(ValueError):
            pdf.restore(layout, merge=True)
        assert pdf.store() == before


def test_merge_argument_is_a_boolean(source):
    with Converter(stream=source) as pdf, pytest.raises(TypeError, match="merge"):
        pdf.restore({"pages": []}, merge=1)


def test_duplicated_worker_pages_fail_instead_of_silently_overwriting(source):
    with Converter(stream=source) as pdf:
        pdf.parse(pages=[0])
        with pytest.raises(ValueError, match="Duplicate"):
            restore_layout([pdf.store(), pdf.store()], 3, selected=[0, 1])


def test_incomplete_worker_outputs_leave_previous_destination(source, tmp_path, monkeypatch):
    dest = tmp_path / "result.docx"
    dest.write_bytes(b"previous")

    def incomplete(jobs):
        for _, args in jobs:
            args[-1].write_text(json.dumps({"page_cnt": 3, "pages": []}))

    monkeypatch.setattr(workers, "_run_workers", incomplete)
    with Converter(stream=source) as pdf:
        with pytest.raises(ValueError, match="selected pages"):
            pdf.convert(dest, pages=[0, 2], multi_processing=True)
        assert not pdf.pages
    assert dest.read_bytes() == b"previous"


@pytest.mark.parametrize("add_page", [True, False])
def test_live_page_count_matches_inspection_conversion_and_snapshots(source, add_page):
    with Converter(stream=source) as pdf:
        if add_page:
            pdf.fitz_doc.new_page().insert_text((50, 90), "Page D")
            expected = ["Page A", "Page B", "Page C", "Page D"]
        else:
            pdf.fitz_doc.delete_page(1)
            expected = ["Page A", "Page C"]
        report = pdf.inspect()
        assert len(report["pages"]) == report["page_count"] == pdf.page_count == len(expected)
        assert pdf.compare(pdf.fitz_doc.tobytes())["selected_page_count"] == len(expected)
        pdf.convert(BytesIO(), multi_processing=True, cpu_count=1)
        saved = pdf.store()
        assert saved["page_cnt"] == len(expected)
        pdf.restore(saved)
        assert _words(pdf) == expected

    assert pdf.page_count == len(expected)
    pdf.clear_layout()
    pdf.restore(saved)
    assert _words(pdf) == expected


def test_close_remembers_edits_even_without_reading_the_count(source):
    with Converter(stream=source) as pdf:
        pdf.fitz_doc.delete_page(-1)
    assert pdf.page_count == 2


@pytest.mark.parametrize("add_page", [True, False])
def test_stale_layout_must_be_replaced_before_merging(source, add_page):
    with Converter(stream=source) as pdf:
        pdf.parse(pages=[0])
        original = pdf.store()
        if add_page:
            pdf.fitz_doc.new_page()
        else:
            pdf.fitz_doc.delete_page(0)
        with Converter(stream=pdf.fitz_doc.tobytes()) as edited:
            current = edited.parse(pages=[0]).store()
        with pytest.raises(ValueError, match="page count changed"):
            pdf.restore(current, merge=True)
        assert pdf.store() == original
        pdf.restore(current)
        assert _words(pdf) == ["Page A" if add_page else "Page B"]
