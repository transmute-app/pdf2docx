"""Drive real Tk controls on a virtual display. See the contribution guide."""

import os
import time

import pymupdf
import pytest

pytestmark = [pytest.mark.filterwarnings("error::pytest.PytestUnraisableExceptionWarning"), pytest.mark.skipif(
    os.environ.get("PDF2DOCX_TEST_TK") != "1",
    reason="Opt into window tests on a desktop or under Xvfb",
)]


@pytest.fixture
def app():
    from pdf2docx.gui.App import App

    window = App()
    window.update()
    try:
        yield window
    finally:
        if window.widget.running:
            window.widget.cancel()
            wait_for_jobs(window)
        if window.children:
            window.destroy()


def wait_for_jobs(app):
    stop = time.monotonic() + 15
    while app.widget.running and time.monotonic() < stop:
        app.update()
        time.sleep(0.005)
    assert not app.widget.running


def choose(app, monkeypatch, *paths):
    monkeypatch.setattr("tkinter.filedialog.askopenfilenames", lambda **kw: [str(p) for p in paths])
    app.widget.add_button.invoke()
    app.update()


def test_choose_remove_browse_and_close(app, monkeypatch, tmp_path):
    ui = app.widget
    assert ui.action.instate(["disabled"])
    ui.start()
    ui.cancel()
    ui.remove()
    first, second = tmp_path / "a.pdf", tmp_path / "b.pdf"
    choose(app, monkeypatch, first, second, first)
    assert ui.sources == [first, second]
    assert ui.folder.get() == str(tmp_path)
    assert ui.action.instate(["!disabled"])
    choose(app, monkeypatch)  # Cancel the file picker.
    assert ui.sources == [first, second]
    monkeypatch.setattr("tkinter.filedialog.askdirectory", lambda **kw: "")
    ui.folder_button.invoke()
    assert ui.folder.get() == str(tmp_path)
    monkeypatch.setattr("tkinter.filedialog.askdirectory", lambda **kw: str(tmp_path.parent))
    ui.folder_button.invoke()
    assert ui.folder.get() == str(tmp_path.parent)
    ui.files.selection_set("0", "1")
    app.update()
    assert ui.detail.get() == "2 files selected"
    ui.files.selection_set("0")
    app.update()
    assert ui.detail.get() == str(first)
    ui.files.focus_force()
    ui.files.event_generate("<Delete>")
    app.update()
    assert ui.sources == [second]
    ui.files.selection_set("0")
    app.update()
    ui.remove_button.invoke()
    assert not ui.sources and ui.action.instate(["disabled"])
    app._on_closing()
    assert not app.children


def test_real_background_conversion_with_failure(app, monkeypatch, tmp_path):
    source = tmp_path / "file with spaces.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((50, 50), "Document")
        pdf.save(source)
    choose(app, monkeypatch, tmp_path / "missing.pdf", source)
    ui = app.widget
    ui.action.invoke()
    assert ui.add_button.instate(["disabled"])
    assert ui.action["text"] == "Cancel"
    ui.start()  # Re-entry must not start another worker.
    wait_for_jobs(app)
    assert ui.files.set("0", "result") == "Failed"
    assert "missing.pdf" in ui.detail.get()
    assert ui.files.set("1", "result") == "file with spaces.docx"
    assert list(tmp_path.glob("*.docx")) == [source.with_suffix(".docx")]
    assert ui.status["text"] == "1 saved   ·   1 failed"
    assert ui.progress["value"] == 2
    assert ui.add_button.instate(["!disabled"])
    ui.files.selection_set("1")
    app.update()
    assert str(source.with_suffix(".docx")) in ui.detail.get()


@pytest.mark.parametrize("close", [True, False])
def test_cancel_and_close_while_busy(app, monkeypatch, tmp_path, close):
    choose(app, monkeypatch, tmp_path / "first.pdf", tmp_path / "second.pdf")
    ui = app.widget
    ui.action.invoke()
    ui.files.selection_set("0")
    ui.remove()
    assert len(ui.sources) == 2
    monkeypatch.setattr("tkinter.messagebox.askokcancel", lambda *a, **kw: close)
    app._on_closing()
    if not close:
        assert ui.running and not ui.batch.stopping
        ui.action.focus_force()
        app.update()
        app.event_generate("<Escape>")
    assert ui.batch.stopping
    wait_for_jobs(app)
    if close:
        assert not app.children
    else:
        assert ui.files.set("0", "result") == "Cancelled"
        assert ui.files.set("1", "result") == "Cancelled"
        assert "2 stopped" in ui.status["text"]
        assert ui.action.instate(["!disabled"])


def test_start_failure_allows_retry(app, monkeypatch, tmp_path):
    from pdf2docx.gui import MainFrame

    def fail(*args):
        raise OSError("Worker unavailable")

    errors = []
    monkeypatch.setattr(MainFrame, "Batch", fail)
    monkeypatch.setattr("tkinter.messagebox.showerror", lambda *a, **kw: errors.append(a))
    choose(app, monkeypatch, tmp_path / "test.pdf")
    app.widget.action.invoke()
    assert errors[0][1] == "Worker unavailable"
    assert not app.widget.running
    assert app.widget.action.instate(["!disabled"])
