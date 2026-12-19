"""Build the static guide and its downloadable example from this checkout."""

import ast
import csv
from hashlib import sha256
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from docx import Document
from lxml import html
import pymupdf

from pdf2docx import Converter


def sample(path):
    ink = (0.08, 0.14, 0.24)
    coral = (0.92, 0.22, 0.18)
    gray = (0.30, 0.37, 0.48)
    rule = (0.81, 0.84, 0.89)
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=420, height=480)

        def text(x, y, value, size=12, color=ink, bold=False):
            page.insert_text(
                (x, y),
                value,
                fontsize=size,
                color=color,
                fontname="hebo" if bold else "helv",
            )

        text(36, 44, "SOLAR   /   FIELD REPORT", 10, coral, True)
        text(335, 44, "Q2 2026", 10, gray, True)
        text(35, 94, "Energy production", 33, ink, True)
        text(36, 122, "Weekly readings from the rooftop array, in kWh.", 14, gray)

        # Embed the chart as an image. The surrounding text and table stay editable.
        with pymupdf.open() as chart:
            plot = chart.new_page(width=348, height=115)
            for y in (14, 46, 78, 110):
                plot.draw_line((0, y), (348, y), color=rule, width=0.6)
            for i, height in enumerate(
                (40, 32, 49, 55, 50, 67, 72, 64, 81, 95, 89, 106)
            ):
                x = 5 + 29 * i
                color = coral if i >= 8 else ink
                plot.draw_rect((x, 110 - height, x + 19, 110), fill=color, color=None)
            image = plot.get_pixmap(matrix=pymupdf.Matrix(3, 3))
            page.insert_image((36, 145, 384, 260), stream=image.tobytes())

        rows = [
            ("Month", "Output", "Peak week"),
            ("April", "176 kWh", "55 kWh"),
            ("May", "253 kWh", "72 kWh"),
            ("June", "371 kWh", "106 kWh"),
        ]
        for i in range(5):
            y = 286 + 33 * i
            page.draw_line((36, y), (384, y), color=rule)
        for x in (36, 152, 268, 384):
            page.draw_line((x, 286), (x, 418), color=rule)
        for row, values in enumerate(rows):
            for col, value in enumerate(values):
                text(48 + 116 * col, 307 + 33 * row, value, 12, ink, row == 0)
        pdf.save(path, deflate=True)


def preview(source, image):
    with pymupdf.open(source) as pdf:
        if len(pdf) != 1:
            raise ValueError(f"Expected one page in {source}")
        pdf[0].get_pixmap(matrix=pymupdf.Matrix(2, 2)).save(image)


def prepare_pages(output):
    """Check local links and give cached assets a new URL when bytes change."""
    output = output.resolve()
    pages = {path: html.parse(str(path)) for path in output.rglob("*.html")}
    for page, tree in pages.items():
        ids = tree.xpath("//@id")
        if len(set(ids)) != len(ids):
            raise ValueError(f"Duplicate ID on {page}")
        source = page.read_text(encoding="utf-8")
        for code in tree.xpath("//pre/code"):
            example = code.text_content()
            if example.startswith(("from ", "import ")):
                ast.parse(example, filename=page.name)
        for link in tree.xpath("//@href | //@src"):
            url = urlsplit(link)
            if url.scheme or url.netloc:
                continue
            target = (page.parent / url.path).resolve() if url.path else page
            if target.is_dir():
                target /= "index.html"
            if not target.is_relative_to(output) or not target.is_file():
                raise ValueError(f"Missing local file on {page.name}: {link}")
            if url.fragment and target in pages:
                if url.fragment not in pages[target].xpath("//@id"):
                    raise ValueError(f"Missing section on {page.name}: {link}")
            if target in pages or url.query or url.fragment:
                continue
            version = sha256(target.read_bytes()).hexdigest()[:12]
            source = re.sub(
                rf'((?:src|href)="){re.escape(link)}"',
                lambda match: f'{match[1]}{link}?v={version}"',
                source,
            )
        page.write_text(source, encoding="utf-8")


def build():
    output = Path("build/site")
    shutil.copytree("site", output, dirs_exist_ok=True)
    pdf = output / "report.pdf"
    docx = output / "report.docx"
    sample(pdf)
    with Converter(pdf) as converter:
        converter.convert(docx, raw_exceptions=True)
        table = output / "report.csv"
        count = converter.export_tables_csv(table)
    with table.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.reader(stream))
    if count != 1 or len(rows) != 4 or rows[-1] != ["June", "371 kWh", "106 kWh"]:
        raise ValueError("Missing sample rows in exported CSV")
    document = Document(docx)
    if (
        not document.inline_shapes
        or document.tables[0].cell(3, 1).text.strip() != "371 kWh"
    ):
        raise ValueError("Missing chart or editable sample data")
    preview(pdf, output / "original.png")
    office = (
        shutil.which("soffice")
        or "/Applications/LibreOffice.app/Contents/MacOS/soffice"
    )
    with TemporaryDirectory() as scratch:
        root = Path(scratch)
        subprocess.run(
            [
                office,
                "--headless",
                "-env:UserInstallation=" + (root / "profile").as_uri(),
                "--convert-to",
                "pdf",
                "--outdir",
                scratch,
                str(docx),
            ],
            check=True,
            timeout=90,
        )
        preview(root / "report.pdf", output / "converted.png")
    prepare_pages(output)


if __name__ == "__main__":
    build()
