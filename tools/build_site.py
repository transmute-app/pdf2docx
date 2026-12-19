"""Build the static guide and its downloadable example from this checkout."""

from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from docx import Document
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


def build():
    output = Path("build/site")
    shutil.copytree("site", output, dirs_exist_ok=True)
    pdf = output / "report.pdf"
    docx = output / "report.docx"
    sample(pdf)
    with Converter(pdf) as converter:
        converter.convert(docx, raw_exceptions=True)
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


if __name__ == "__main__":
    build()
