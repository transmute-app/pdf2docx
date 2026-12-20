"""Right-to-left text stays editable and numerals keep their internal order."""

from io import BytesIO

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter
from pdf2docx.page.rtl import logical_lines


def source(*labels, direction="rtl"):
    with fitz.open() as doc:
        page = doc.new_page(width=450, height=310)
        for i, value in enumerate(labels):
            bottom = page.insert_htmlbox(
                fitz.Rect(10, 20 + i * 26, 440, 65 + i * 26),
                f'<div dir="{direction}" style="font-size:16pt">{value}</div>',
            )[0]
            assert bottom >= 0
        return doc.tobytes()


def words(doc):
    return " ".join(" ".join(p.text for p in doc.paragraphs).split())


@pytest.mark.parametrize("label", [
    "סיכום 2026 בעברית",
    "עברית 2026 באנגלית PDF דוגמה",
    "تقرير 2026 في مصر",
    'מספר 123, עלות 15.75 ש"ח.',
    "2026 דוח הוצאות",
])
@pytest.mark.parametrize("mode", ["direct", "layout", "batched"])
def test_adjacent_fragments_in_one_line(tmp_path, label, mode):
    data = source(label)
    out = tmp_path / "rtl.docx"
    with Converter(stream=data) as pdf:
        if mode == "batched":
            pdf.convert_batched(out, batch_size=1, sort=True)
        elif mode == "layout":
            pdf.parse()
            with Converter(stream=data) as restored:
                restored.restore(pdf.store())
                restored.make_docx(out)
        else:
            pdf.convert(out)
    doc = Document(out)
    assert [p.text for p in doc.paragraphs if p.text] == [label]
    assert not doc.tables


@pytest.mark.parametrize("direction,label", [
    ("ltr", "ABC עברית hello"), ("rtl", "אחד <b>שתיים</b> שלוש"),
    ("rtl", "שלום עולם"), ("rtl", "سنة 2026"),
])
def test_keep_correctly_ordered_text(direction, label):
    out = BytesIO()
    with Converter(stream=source(label, direction=direction)) as pdf:
        pdf.convert(out)
    assert words(Document(out)) == label.replace("<b>", "").replace("</b>", "")


def test_reflowed_words_are_separated():
    labels = ("מילים בשורה הראשונה", "מילים בשורה השנייה", "מילים בשורה השלישית")
    out = BytesIO()
    with Converter(stream=source(*labels)) as pdf:
        pdf.convert(out)
    assert words(Document(out)) == " ".join(labels)


def line(value, positions, baseline=30):
    bbox = (min(positions), baseline-10, max(positions)+5, baseline)
    chars = [
        {"c": c, "origin": (x, baseline)} for c, x in zip(value, positions, strict=True)
    ]
    span = {"chars": chars, "size": 10, "origin": chars[0]["origin"], "bbox": bbox}
    return {"spans": [span], "dir": (1, 0), "bbox": bbox}


def text(line):
    return "".join(c["c"] for span in line["spans"] for c in span["chars"])


@pytest.mark.parametrize("extracted,positions,expected", [
    (".مصر", [5, 20, 15, 10], "مصر."),
    (" سنة2026", [20, 15, 10, 5, 25, 30, 35, 40], "2026 سنة"),
    (" ערך15.75", [20, 15, 10, 5, 25, 30, 35, 40, 45], "15.75 ערך"),
    (" דוח12/03/26", [20, 15, 10, 5, 25, 30, 35, 40, 45, 50, 55, 60], "12/03/26 דוח"),
    (" .عَرَبِي", [0, 5, 20, 20, 15, 15, 10, 10, 6], "عَرَبِي. "),
    ("ﻣﺼﺮ", [20, 15, 10], "مصر"),
    ("שלום PDF", [70, 65, 60, 55, 50, 35, 40, 45], "שלום PDF"),
    ("אב\u200dג", [30, 25, 25, 20], "אב\u200dג"),
    ("AV ②", [10, 14, 20, 25], "AV ②"),
])
def test_misplaced_runs_keep_clusters_and_numbers(extracted, positions, expected):
    result, = logical_lines([line(extracted, positions)])
    assert text(result) == expected
    span, = result["spans"]
    assert span["origin"] == span["chars"][0]["origin"]


@pytest.mark.parametrize("changes", ["row", "column", "rotation", "vertical", "overprint", "unknown"])
def test_unrelated_lines_do_not_merge(changes):
    first = line("שלום", [45, 40, 35, 30])
    second = line(" עולם", [25, 20, 15, 10, 5])
    if changes == "row":
        second = line(" עולם", [25, 20, 15, 10, 5], baseline=35)
    elif changes == "column":
        first = line("שלום", [73, 68, 63, 58])
    elif changes == "rotation":
        second["dir"] = (0, -1)
    elif changes == "vertical":
        second["wmode"] = 1
    elif changes == "overprint":
        first = line("שלום", [35, 30, 25, 20])
    else:
        del second["spans"][0]["origin"]
    assert len(logical_lines([first, second])) == 2
