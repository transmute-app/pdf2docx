"""Exercise the visual job's download logic without accessing the network."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
import runpy
from unittest.mock import Mock
from urllib.error import HTTPError, URLError
from zipfile import ZipFile

import pytest

URL = "https://example.org/schema.zip"
DATA = b"verified"
SOURCE = URL, sha256(DATA).hexdigest()


@pytest.fixture
def loader(monkeypatch):
    fetch = runpy.run_path(str(Path(__file__).parents[1] / "tools" / "validate_docx.py"))["fetch"]
    request = Mock()
    monkeypatch.setitem(fetch.__globals__, "urlopen", request)
    monkeypatch.setitem(fetch.__globals__, "sleep", Mock())
    return fetch, request


def test_retries_transient_failures_and_rechecks_cache(tmp_path, loader):
    fetch, request = loader
    request.side_effect = [URLError("timeout"), TimeoutError(), BytesIO(DATA)]
    assert fetch(SOURCE, tmp_path) == DATA
    assert fetch(SOURCE, tmp_path) == DATA
    (tmp_path / "schema.zip").write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="Unexpected digest"):
        fetch(SOURCE, tmp_path)
    assert request.call_count == 3


def test_failed_fetch_leaves_no_cache(tmp_path, loader):
    fetch, request = loader
    request.side_effect = HTTPError(URL, 503, "unavailable", None, None)
    with pytest.raises(HTTPError):
        fetch(SOURCE, tmp_path)
    assert request.call_count == 3
    assert not list(tmp_path.iterdir())


def test_no_retry_for_permanent_errors(tmp_path, loader):
    fetch, request = loader
    request.side_effect = HTTPError(URL, 404, "not found", None, None)
    with pytest.raises(HTTPError):
        fetch(SOURCE, tmp_path)
    assert request.call_count == 1


def test_never_cache_mismatched_download(tmp_path, loader):
    fetch, request = loader
    request.return_value = BytesIO(b"corrupt")
    with pytest.raises(ValueError, match="Unexpected digest"):
        fetch(SOURCE, tmp_path)
    assert request.call_count == 1
    assert not list(tmp_path.iterdir())


def test_validate_every_header_and_footer_but_skip_relationships(tmp_path):
    validate = runpy.run_path(str(Path(__file__).parents[1] / "tools" / "validate_docx.py"))["validate"]
    example = tmp_path / "output.docx"
    with ZipFile(example, "w") as archive:
        archive.writestr("word/document.xml", "<body/>")
        archive.writestr("word/header14.xml", "<head/>")
        archive.writestr("word/_rels/header14.xml.rels", "<relationships/>")
        archive.writestr("word/footer2.xml", "<foot/>")
    schema = Mock()
    schema.validate.side_effect = [True, True, False]
    schema.error_log = []
    assert not validate(example, schema)
    assert [args[0][0].tag for args in schema.validate.call_args_list] == ["body", "head", "foot"]
