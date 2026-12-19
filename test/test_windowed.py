"""Desktop entry points, including runtimes without any standard streams."""

from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile

import pytest

from pdf2docx.main import main


@pytest.mark.parametrize("missing", ["tk", "display", None])
def test_gui_launch(monkeypatch, missing):
    class TkError(Exception):
        pass

    app = Mock(side_effect=TkError if missing == "display" else None)
    tk = None if missing == "tk" else SimpleNamespace(TclError=TkError)
    monkeypatch.setitem(sys.modules, "tkinter", tk)
    monkeypatch.setitem(sys.modules, "pdf2docx.gui.App", SimpleNamespace(App=app))
    monkeypatch.setattr(sys, "argv", ["pdf2docx", "gui"])
    monkeypatch.setattr(sys, "stderr", None)
    if missing is None:
        main()
        app.return_value.mainloop.assert_called_once_with()
    else:
        reason = "needs Tk" if missing == "tk" else "Check your display"
        with pytest.raises(SystemExit, match=reason + ".*pdf2docx convert"):
            main()
        app.return_value.mainloop.assert_not_called()


def test_no_console_with_vector_graphics(tmp_path):
    """Windowed programs may have neither stdout nor stderr, even during import."""
    output = tmp_path / "windowed.docx"
    code = """
import sys
sys.stdin = sys.stdout = sys.stderr = None
sys.__stdin__ = sys.__stdout__ = sys.__stderr__ = None
try:
    import pymupdf
    from pdf2docx import Converter
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((50, 50), "Windowed")
        page.draw_rect((20, 20, 130, 60))
        source = pdf.tobytes()
    with Converter(stream=source) as converter:
        converter.convert(sys.argv[1])
except BaseException:
    import traceback
    with open(sys.argv[2], "w", encoding="utf-8") as log:
        traceback.print_exc(file=log)
    raise
"""
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    executable = pythonw if sys.platform == "win32" and pythonw.is_file() else sys.executable
    log = tmp_path / "error.txt"
    result = subprocess.run([executable, "-c", code, output, log], timeout=60)
    assert not log.exists(), log.read_text(encoding="utf-8")
    assert result.returncode == 0
    with ZipFile(output) as doc:
        assert b"Windowed" in doc.read("word/document.xml")
