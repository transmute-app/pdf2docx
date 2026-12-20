"""Run the repository's built guide examples with disposable inputs and outputs."""

import ast
import csv
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory

from docx import Document
from lxml import html
import pymupdf as fitz


ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "build" / "site"


def samples():
    """Use the guide's real downloads plus fixtures for page ranges and OCR."""
    files = ("report.pdf", "arrays.pdf", "readings.pdf", "months.pdf", "photo.pdf", "bilingual.pdf",
             "rendered.pdf", "mean.pdf", "manuscript.pdf", "borderless.pdf")
    data = {name: (SITE / name).read_bytes() for name in files}
    with fitz.open(stream=data["photo.pdf"], filetype="pdf") as scan:
        if scan[0].get_text().strip() or not scan[0].get_images():
            raise ValueError("The OCR example requires an image-only page")
    with fitz.open() as pdf:
        for i in range(22):
            pdf.new_page().insert_text((55, 55), f"Page {i + 1}")
        data["catalog.pdf"] = pdf.tobytes()
    with fitz.open() as pdf:
        page = pdf.new_page()
        page.insert_text((55, 55), "Existing OCR layer", render_mode=3)
        page.insert_text((55, 85), "Visible caption")
        data["scan.pdf"] = pdf.tobytes()
    return data


def command(code, folder):
    """Use the active interpreter for both Python and shell examples."""
    if code.startswith(("pip install ", "python -m pip install ")):
        return None  # Never install from the guide.
    if code.startswith(("pdf2docx ", "python -m pdf2docx ")):
        args = shlex.split(code.removeprefix("python -m "))
        return [sys.executable, "-m", "pdf2docx", *args[1:]]
    # A script file exercises the real multiprocessing import guard.
    script = folder / "example.py"
    script.write_text(code, encoding="utf-8")
    return [sys.executable, str(script)]


def promised_outputs(code):
    """Collect literal output filenames without executing the snippet again."""
    if code.startswith(("pdf2docx ", "python -m pdf2docx ")):
        args = shlex.split(code.removeprefix("python -m "))
        if args[:3] == ["pdf2docx", "debug", "report.pdf"]:
            return {"report.docx", "debug_report.pdf", "layout.json"}
        names = (arg.split("=", 1)[-1] for arg in args)
    else:
        names = (node.value for node in ast.walk(ast.parse(code)) if isinstance(node, ast.Constant))
    return {name for name in names if isinstance(name, str) and name.endswith((".docx", ".csv", ".json"))}


def verify(folder, sources, code):
    """Open every generated document and check the examples' promised selections."""
    for name in promised_outputs(code):
        if not (folder / name).is_file():
            raise ValueError(f"Example did not create {name}")
    for name, source in sources.items():
        if (folder / name).read_bytes() != source:
            raise ValueError(f"Example changed {name}")
    for path in folder.glob("*.docx"):
        doc = Document(path)
        if not doc.sections:
            raise ValueError(f"No sections in {path.name}")
        if path.name == "tables.docx":
            table, = doc.tables
            if (any(p.text for p in doc.paragraphs) or doc.inline_shapes
                    or table.cell(3, 1).text != "371 kWh"):
                raise ValueError("Expected only the editable sample table")
        if path.name == "readings.docx":
            table, = doc.tables
            if len(table.rows) != 6 or table.cell(5, 0).text != "August":
                raise ValueError("The continued table should be editable as one grid")
        if path.name in ("months.docx", "body.docx"):
            text = " ".join(doc.element.body.xpath(".//w:t/text()"))
            if "FIELD REPORT" in text or "Page 1 of 3" in text or "June" not in text:
                raise ValueError("Unexpected text in the body of the monthly report")
            footers = [s.footer.paragraphs[0].text for s in doc.sections]
            wanted = [f"Page {i} of 3" for i in range(1, 4)] if path.name == "months.docx" else [""] * 3
            if footers != wanted:
                raise ValueError("Unexpected monthly report page numbers")
        if path.name in ("review.docx", "clean.docx"):
            body = doc.element.body
            text = "".join(body.xpath(".//w:t/text()"))
            expected = ["57"] if path.name == "review.docx" else []
            if (body.xpath(".//w:lnNumType/@w:start") != expected or "58" in text
                    or "morning readings" not in text or "both visits" not in text):
                raise ValueError("Unexpected manuscript numbering or text")
        if path.name == "marked.docx":
            names = doc.element.body.xpath(".//w:bookmarkStart/@w:name")
            if names != ["PdfPage1", "PdfPage3"] or len(doc.sections) != 2:
                raise ValueError(f"Unexpected page bookmarks: {names}")
        if path.name == "outlined.docx":
            titles = [p.text for p in doc.paragraphs if p.style.name == "Heading 1"]
            if titles != ["Energy production"]:
                raise ValueError(f"Unexpected sample headings: {titles}")
        if path.name == "bilingual.docx":
            labels = [p.text for p in doc.paragraphs if p._p.xpath("./w:pPr/w:bidi")]
            if labels != ["דוח 2026", "تقرير ٢٠٢٦"]:
                raise ValueError("Unexpected labels in the bilingual example")
        if path.name == "mean.docx":
            body = doc.element.body
            if body.xpath(".//wp:docPr/@descr") != ["Displayed equation"]:
                raise ValueError("Expected one formula picture")
            text = "".join(body.xpath(".//w:t/text()"))
            if "the mean is 7" not in text or "(1)" not in text or "a + b" in text:
                raise ValueError("Expected editable caption and equation number")
        if path.name == "recognized.docx":
            lines = [" ".join(p.text.split()) for p in doc.paragraphs if p.text.strip()]
            if lines != ["Monthly report", "Total output 371 kWh", "North station 2026"]:
                raise ValueError(f"Unexpected OCR results: {lines}")
        if path.name == "text.docx":
            if [p.text for p in doc.paragraphs if p.text] != ["Existing OCR layer"]:
                raise ValueError("The OCR example lost text or included the visible caption")
        selection = {
            "chapter.docx": range(2, 22),
            "appendix.docx": [22],
            "catalog.docx": range(1, 23),
            "excerpt.docx": [1, 4] if "--pages" in code else [2, 3],
            "sections.docx": [1, 3, 5],
        }.get(path.name)
        if selection:
            pages = [p.text for p in doc.paragraphs if p.text]
            if len(doc.sections) != len(selection) or pages != [f"Page {i}" for i in selection]:
                raise ValueError(f"Unexpected page selection for {path.name}: {pages}")
    for path in folder.glob("*.json"):
        if not json.loads(path.read_text(encoding="utf-8"))["pages"]:
            raise ValueError(f"No saved pages in {path.name}")
    for path in folder.glob("*.csv"):
        with path.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.reader(stream))
            if path.name == "borderless.csv" and (
                len(rows) != 4 or rows[0] != ["Month", "Output", "Peak week"]
                or any(len(row) != 3 for row in rows)
            ):
                raise ValueError("Unexpected heading, footer or column in the borderless table")
            if path.name == "readings.csv" and (len(rows) != 6 or rows[-1][0] != "August"):
                raise ValueError("Expected one combined CSV with all readings")
            if ["June", "371 kWh", "106 kWh"] not in rows:
                raise ValueError(f"Missing sample data in {path.name}")
    for path in folder.glob("*.pdf"):
        if path.name not in sources:
            with fitz.open(path) as pdf:
                if not len(pdf):
                    raise ValueError(f"No plots in {path.name}")


def run(code, sources):
    with TemporaryDirectory() as directory:
        folder = Path(directory)
        args = command(code, folder)
        if args is None:
            return False
        for name, data in sources.items():
            (folder / name).write_bytes(data)
        result = subprocess.run(
            args, cwd=folder, env={**os.environ, "PYTHONPATH": str(ROOT)},
            stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
        )
        if result.returncode:
            raise RuntimeError(result.stderr.decode(errors="replace"))
        if code == "pdf2docx compare report.pdf rendered.pdf":
            report = json.loads(result.stdout)
            row, = report["pages"]
            if row["character_recall"] < 0.95 or not 0.5 < row["ssim"] <= 1:
                raise ValueError("Unexpected differences in the rendered sample")
        if code == "pdf2docx inspect photo.pdf":
            report = json.loads(result.stdout)
            if report["page_count"] != 1 or report["pages"][0]["kind"] != "image":
                raise ValueError("Expected a single image-only page")
        verify(folder, sources, code)
        return True


def main():
    sources = samples()
    count = 0
    for path in sorted(SITE.rglob("*.html")):
        tree = html.parse(str(path))
        for example in tree.xpath('//pre/code | //div[@class="snippet"]/code'):
            code = example.text_content().strip()
            try:
                count += run(code, sources)
            except Exception as exc:
                raise RuntimeError(f"{path.relative_to(SITE)} line {example.sourceline}\n{code}") from exc
    if not count:
        raise RuntimeError("No runnable examples found in the built guide")
    print(f"Verified {count} guide examples")


if __name__ == "__main__":
    main()
