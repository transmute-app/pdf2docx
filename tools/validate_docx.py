"""Validate generated Word document parts against pinned ECMA-376 Transitional schemas.

Run after the visual suite with the pytest --basetemp directory as the argument.
This developer tool is outside the package and is never run during conversion.
"""

import argparse
from hashlib import sha256
from http.client import IncompleteRead
from io import BytesIO
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import sleep
from urllib.error import HTTPError
from urllib.request import urlopen
from zipfile import ZipFile

from lxml import etree


ECMA = (
    "https://ecma-international.org/wp-content/uploads/ECMA-376-4_5th_edition_december_2016.zip",
    "bd25da1109f73762356596918bf5ff8b74a1331642dba5f1c1d1dfc6bed34ecd",
)
XML = (
    "https://www.w3.org/2009/01/xml.xsd",
    "cc701736c42cc64126fad063bb95f94484b5de3b5f808a86ea098b0957aff829",
)
XML_NS = "http://www.w3.org/XML/1998/namespace"
IGNORABLE = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Ignorable"


def download(url):
    for attempt in range(3):
        try:
            with urlopen(url, timeout=45) as response:
                return response.read()
        except (OSError, IncompleteRead) as error:
            if isinstance(error, HTTPError) and error.code < 500 and error.code not in (408, 429):
                raise
            if attempt == 2:
                raise
            print(f"Retrying {url} after {error}", flush=True)
            sleep(2 ** attempt)


def fetch(source, cache):
    url, expected = source
    local = cache / url.rsplit("/", 1)[-1]
    if local.is_file():
        data = local.read_bytes()
    else:
        data = download(url)
    if sha256(data).hexdigest() != expected:
        raise ValueError(f"Unexpected digest for {local.name}. Check the schema source.")
    if not local.is_file():
        local.write_bytes(data)
    return data


def load_schema(cache):
    cache.mkdir(parents=True, exist_ok=True)
    with ZipFile(BytesIO(fetch(ECMA, cache))) as outer:
        archive = outer.read("OfficeOpenXML-XMLSchema-Transitional.zip")
    with TemporaryDirectory() as folder, ZipFile(BytesIO(archive)) as schemas:
        root = Path(folder)
        (root / "xml.xsd").write_bytes(fetch(XML, cache))
        for name in schemas.namelist():
            if name.endswith(".xsd") and Path(name).name == name:
                # The ECMA schema imports the XML namespace without a location.
                # Bind it to the W3C copy locally for reproducible validation.
                data = schemas.read(name).replace(
                    f'namespace="{XML_NS}"/>'.encode(),
                    f'namespace="{XML_NS}" schemaLocation="xml.xsd"/>'.encode(),
                )
                (root / name).write_bytes(data)
        parser = etree.XMLParser(no_network=True, resolve_entities=False)
        return etree.XMLSchema(etree.parse(str(root / "wml.xsd"), parser))


def validate(path, schema):
    with ZipFile(path) as archive:
        parser = etree.XMLParser(no_network=True, resolve_entities=False)
        parts = ["word/document.xml", *(name for name in archive.namelist()
                                      if re.fullmatch(r"word/(?:header|footer)\d+\.xml", name))]
        for name in parts:
            document = etree.fromstring(archive.read(name), parser)
            # Remove the compatibility declaration from this in-memory copy only.
            document.attrib.pop(IGNORABLE, None)
            if not schema.validate(document):
                for error in list(schema.error_log)[:5]:
                    print(f"{path.name} {name} {error.path} {error.message}")
                return False
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="Visual output directory or an individual DOCX")
    parser.add_argument("--cache", type=Path, help="Directory to retain verified schema downloads")
    args = parser.parse_args()
    paths = sorted(args.path.rglob("*.pdf.docx")) if args.path.is_dir() else [args.path]
    if not paths:
        parser.error("No converted *.pdf.docx files found")
    with TemporaryDirectory() as tmp:
        schema = load_schema(args.cache or Path(tmp))
    failures = [p for p in paths if not validate(p, schema)]
    if failures:
        raise SystemExit(f"Invalid document markup in {len(failures)} of {len(paths)} files")
    print(f"Validated document, header and footer XML in {len(paths)} files")


if __name__ == "__main__":
    main()
