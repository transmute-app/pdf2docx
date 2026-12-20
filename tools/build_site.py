"""Build the static guide and its downloadable example from this checkout."""

import ast
import csv
from hashlib import sha256
import json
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

ROWS = [
    ("Month", "Output", "Peak week"),
    ("April", "176 kWh", "55 kWh"),
    ("May", "253 kWh", "72 kWh"),
    ("June", "371 kWh", "106 kWh"),
]


def sample(path, *, nested=False):
    ink = (0.08, 0.14, 0.24)
    coral = (0.92, 0.22, 0.18)
    gray = (0.30, 0.37, 0.48)
    rule = (0.81, 0.84, 0.89)
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=420, height=360 if nested else 480)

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
        if nested:
            text(35, 94, "Output by array", 33, ink, True)
            text(36, 122, "Monthly totals for the second quarter.", 14, gray)
            for y in (146, 180, 324):
                page.draw_line((36, y), (384, y), color=rule)
            for x in (36, 150, 384):
                page.draw_line((x, 146), (x, 324), color=rule)
            text(48, 167, "Array", bold=True)
            text(162, 167, "Monthly readings", bold=True)
            text(48, 212, "Rooftop")
            for y in (194, 223, 252, 281, 310):
                page.draw_line((164, y), (370, y), color=rule)
            for x in (164, 255, 370):
                page.draw_line((x, 194), (x, 310), color=rule)
            for index, (month, value, _) in enumerate(ROWS):
                text(176, 212 + index * 29, month, bold=index == 0)
                text(267, 212 + index * 29, value, bold=index == 0)
            pdf.save(path, deflate=True)
            return

        pdf.set_toc([[1, "Energy production", 1]])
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

        for i in range(5):
            y = 286 + 33 * i
            page.draw_line((36, y), (384, y), color=rule)
        for x in (36, 152, 268, 384):
            page.draw_line((x, 286), (x, 418), color=rule)
        for row, values in enumerate(ROWS):
            for col, value in enumerate(values):
                text(48 + 116 * col, 307 + 33 * row, value, 12, ink, row == 0)
        pdf.save(path, deflate=True)


def borderless_sample(output):
    """Place a heading and a two-part footer well away from the data rows."""
    source = output / "borderless.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=420, height=360)
        ink = (0.08, 0.14, 0.24)
        coral = (0.80, 0.20, 0.16)
        page.insert_text((36, 48), "Energy production", fontsize=22, fontname="hebo", color=ink)
        for i, row in enumerate(ROWS):
            for x, value in zip([36, 162, 298], row):
                page.insert_text((x, 132 + 28 * i), value, fontsize=13,
                                 fontname="helv" if i else "hebo", color=ink if i else coral)
        page.insert_text((36, 330), "Quarterly report", fontsize=10, color=ink)
        page.insert_text((370, 330), "18", fontsize=10, color=ink)
        pdf.save(source, deflate=True)
    with Converter(source) as pdf:
        if pdf.extract_tables():
            raise ValueError("The borderless sample cannot contain a ruled table")
        pdf.export_tables_csv(output / "borderless.csv", extract_stream_table=True)
    with (output / "borderless.csv").open(encoding="utf-8", newline="") as stream:
        if list(csv.reader(stream)) != list(map(list, ROWS)):
            raise ValueError("Expected one borderless table without the page number")


def continued_sample(output):
    """Demonstrate a ruled table that carries over to the following page."""
    source = output / "readings.pdf"
    ink = (0.08, 0.14, 0.24)
    rule = (0.67, 0.72, 0.79)
    months = [*ROWS, ("July", "389 kWh", "113 kWh"), ("August", "340 kWh", "98 kWh")]
    with pymupdf.open() as doc:
        for first, rows in ((True, months[:4]), (False, months[4:])):
            page = doc.new_page(width=420, height=300)
            top = 132 if first else 36
            if first:
                page.insert_text((36, 43), "SOLAR   /   FIELD REPORT", fontsize=10,
                                 color=(0.92, 0.22, 0.18), fontname="hebo")
                page.insert_text((35, 103), "Monthly readings", fontsize=28,
                                 color=ink, fontname="hebo")
            for x in (36, 152, 268, 384):
                page.draw_line((x, top), (x, top + len(rows) * 33), color=rule)
            for i in range(len(rows) + 1):
                y = top + 33 * i
                page.draw_line((36, y), (384, y), color=rule)
            for i, row in enumerate(rows):
                for j, value in enumerate(row):
                    page.insert_text((48 + 116 * j, top + 21 + 33 * i), value, fontsize=12,
                                     color=ink, fontname="hebo" if first and not i else "helv")
        doc.save(source, deflate=True)
    with Converter(source) as pdf:
        records = pdf.extract_tables(join_tables=True, include_metadata=True)
        count = pdf.export_tables_csv(output / "readings.csv", join_tables=True)
        pdf.convert(output / "readings.docx", join_tables=True, raw_exceptions=True)
    table, = Document(output / "readings.docx").tables
    if [[cell.text for cell in row.cells] for row in table.rows] != [list(row) for row in months]:
        raise ValueError("The Word table should contain all six monthly rows")
    if (count != 1 or len(records) != 1 or len(records[0].get("parts", ())) != 2
            or records[0]["rows"] != [list(row) for row in months]):
        raise ValueError("The monthly readings should form a single six-row table")
    (output / "readings.json").write_text(
        json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def bilingual_sample(output):
    """Check editable right-to-left paragraphs with Western and Arabic-Indic numerals."""
    source = output / "bilingual.pdf"
    labels = ["דוח 2026", "تقرير ٢٠٢٦"]
    with pymupdf.open() as doc:
        page = doc.new_page(width=420, height=260)
        page.insert_text((35, 42), "SOLAR   /   ANNUAL REPORT", fontname="hebo",
                         fontsize=12, color=(0.92, 0.22, 0.18))
        for i, label in enumerate(labels):
            y = 65 + i*80
            page.insert_htmlbox(
                pymupdf.Rect(35, y, 385, y+56),
                f'<div dir="rtl" style="font-size:24pt;color:#15243d">{label}</div>',
            )
        doc.save(source, deflate=True)
    target = output / "bilingual.docx"
    with Converter(source) as pdf:
        pdf.convert(target, raw_exceptions=True)
    paragraphs = [p for p in Document(target).paragraphs if p._p.xpath("./w:pPr/w:bidi")]
    if [p.text for p in paragraphs] != labels:
        raise ValueError("Expected two editable right-to-left headings")
    for paragraph in paragraphs:
        for run in paragraph.runs:
            if run._r.xpath("./w:rPr/w:szCs/@w:val") != ["48"]:
                raise ValueError("The label and its year should use the same 24-point type")


def equation_sample(output):
    """An isolated fraction between ordinary paragraphs, without special fonts."""
    path = output / "mean.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=300)
        ink = (0.08, 0.14, 0.24)
        page.insert_text((38, 51), "Mean of two readings", fontname="hebo", fontsize=21, color=ink)
        page.insert_text((38, 84), "Add the two readings, then divide by two.", fontsize=12, color=ink)
        page.insert_text((150, 154), "x =", fontsize=14, color=ink)
        page.insert_text((176, 140), "a + b", fontsize=12, color=ink)
        page.insert_text((186, 165), "2", fontsize=12, color=ink)
        page.draw_line((173, 148), (206, 148), width=0.8, color=ink)
        page.insert_text((334, 154), "(1)", fontsize=12, color=ink)
        page.insert_text((38, 221), "For readings of 6 and 8, the mean is 7.", fontsize=12, color=ink)
        pdf.save(path)
    with Converter(path) as converter:
        converter.convert(output / "mean.docx", rasterize_equations=True)


def scan_sample(output):
    """Rasterize a short report so the download has no text layer."""
    with pymupdf.open() as source:
        page = source.new_page(width=420, height=260)
        page.insert_text((38, 54), "Monthly report", fontsize=23, fontname="hebo")
        page.insert_text((38, 105), "Total output 371 kWh", fontsize=18)
        page.insert_text((38, 159), "North station 2026", fontsize=18)
        image = page.get_pixmap(dpi=288).tobytes("png")
    with pymupdf.open() as doc:
        page = doc.new_page(width=420, height=260)
        page.insert_image(page.rect, stream=image)
        doc.save(output / "photo.pdf", deflate=True)


def manuscript_sample(output):
    """A short passage whose printed margin numbers start partway through a review."""
    lines = (
        "The morning readings were consistent across all three stations.",
        "Shadows from nearby trees reached the east panel just after",
        "noon. The team repeated the measurements on a clear day",
        "and logged each reading by hand. The figures below show",
        "the average from both visits.",
    )
    source = output / "manuscript.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=420, height=184)
        for i, text in enumerate(lines):
            y = 52 + 20 * i
            page.insert_text((32, y), str(58 + i), fontsize=10, color=(0.80, 0.20, 0.16))
            page.insert_text((64, y), text, fontsize=11, color=(0.08, 0.14, 0.24))
        doc.save(source, deflate=True)
    with Converter(source) as pdf:
        pdf.convert(output / "review.docx", line_numbers="word", raw_exceptions=True)


def margin_sample(output):
    """An editable running title, monthly pages and literal page numbers."""
    source = output / "months.pdf"
    ink = (0.08, 0.14, 0.24)
    coral = (0.92, 0.22, 0.18)
    with pymupdf.open() as doc:
        for number, (month, total, peak) in enumerate(ROWS[1:], 1):
            page = doc.new_page(width=420, height=360)
            page.insert_text((36, 30), "SOLAR   /   FIELD REPORT", fontsize=10,
                             color=coral, fontname="hebo")
            page.draw_line((36, 36), (384, 36), color=ink, width=0.6)
            page.insert_text((36, 109), month, fontsize=32, color=ink, fontname="hebo")
            page.insert_text((36, 158), f"Total output     {total}", fontsize=16, color=ink)
            page.insert_text((36, 190), f"Peak week       {peak}", fontsize=16, color=ink)
            page.insert_text((326, 332), f"Page {number} of 3", fontsize=10, color=ink)
        doc.save(source, deflate=True)
    target = output / "months.docx"
    with Converter(source) as pdf:
        pdf.convert(target, headers_footers="word", raw_exceptions=True)
    sections = Document(target).sections
    if len(sections) != 3 or any(
        "FIELD REPORT" not in section.header.paragraphs[0].text
        or section.footer.paragraphs[0].text != f"Page {i} of 3"
        for i, section in enumerate(sections, 1)
    ):
        raise ValueError("The monthly report needs native headers and footers")


def nested_sample(output):
    source = output / "arrays.pdf"
    sample(source, nested=True)
    with Converter(source) as pdf:
        records = pdf.extract_tables(include_metadata=True)
    nested, = records[0]["nested_tables"]
    if (
        (nested["row_index"], nested["column_index"]) != (1, 1)
        or nested["table"]["rows"] != [list(row[:2]) for row in ROWS]
    ):
        raise ValueError("Missing nested readings in sample output")
    (output / "arrays.json").write_text(
        json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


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
        converter.make_docx(output / "tables.docx", tables_only=True)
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
        shutil.copyfile(root / "report.pdf", output / "rendered.pdf")
    nested_sample(output)
    continued_sample(output)
    borderless_sample(output)
    margin_sample(output)
    manuscript_sample(output)
    equation_sample(output)
    scan_sample(output)
    bilingual_sample(output)
    prepare_pages(output)


if __name__ == "__main__":
    build()
