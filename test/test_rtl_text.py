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


@pytest.mark.parametrize("label", [
    "١٢٣٤٥٦٧٨٩٠", "سنة ٢٠٢٦", "عدد ١٢٬٥٠٠ جنيه", "عام ١٢٣٫٤٥",
    "مصر ١٢/٠٢/٢٠٢٦", "مصر ٠٩:٣٠", "مصر ١٢٣ جنيه", "رقم ۱۲۳۴۵ سنة",
    "سنة ١٢٣/٤٥/٦٧", "١٢/٣/٤ سنة", "رقم ١٢ ٣٤ مصر",
])
def test_arabic_indic_numbers_are_editable_in_printed_order(label):
    out = BytesIO()
    with Converter(stream=source(label)) as pdf:
        pdf.convert(out)
    assert words(Document(out)) == label


@pytest.mark.parametrize("mode", ["batched", "worker", "stored"])
def test_arabic_indic_date_survives_layout_boundaries(mode):
    out = BytesIO()
    label = "مصر ١٢/٠٢/٢٠٢٦"
    data = source(label)
    with Converter(stream=data) as pdf:
        if mode == "batched":
            pdf.convert_batched(out)
        elif mode == "stored":
            pdf.parse()
            with Converter(stream=data) as restored:
                restored.restore(pdf.store())
                restored.make_docx(out)
        else:
            pdf.convert(out, multi_processing=True)
    result = Document(out)
    assert words(result) == label
    assert result.element.body.xpath(".//w:bidi")
    assert not result.element.body.xpath(".//w:drawing")


@pytest.mark.parametrize("value,positions,expected", [
    ("٣٢١", [30, 25, 20], "١٢٣"), ("۳۲۱", [30, 25, 20], "۱۲۳"),
    ("١٢٣", [20, 25, 30], "١٢٣"), ("٣٢١", [30, 30, 20], "٣٢١"),
    ("٣٢١", [30, 20, 25], "٣٢١"), ("٣٢١", [130, 25, 20], "٣٢١"),
    ("٥٤٫٣٢١٪", [60, 55, 50, 45, 40, 35, 30], "١٢٣٫٤٥٪"),
    ("321", [30, 25, 20], "321"),
])
def test_numeric_repair_needs_consistent_geometry(value, positions, expected):
    result, = logical_lines([line(value, positions)])
    assert text(result) == expected


@pytest.mark.parametrize("change", ["rotated", "vertical", "missing", "raised"])
def test_do_not_guess_the_order_of_ambiguous_numbers(change):
    original = line("٣٢١", [30, 25, 20])
    if change == "rotated":
        original["dir"] = (0, 1)
    elif change == "vertical":
        original["wmode"] = 1
    elif change == "raised":
        original["spans"][0]["chars"][1]["origin"] = (25, 23)
    else:
        del original["spans"][0]["chars"][1]["origin"]
    result, = logical_lines([original])
    assert text(result) == "٣٢١"


def test_reordering_keeps_style_attached_to_the_correct_digits():
    original = line("٤٣", [40, 35])
    for value, positions in (("/", [30]), ("٢١", [25, 20])):
        original["spans"].extend(line(value, positions)["spans"])
    for span, style in zip(original["spans"], ["year", "slash", "month"]):
        span["font"] = style
    result, = logical_lines([original])
    assert text(result) == "١٢/٣٤"
    assert [span["font"] for span in result["spans"]] == ["month", "slash", "year"]
    assert [span["origin"] for span in result["spans"]] == [(20, 30), (30, 30), (35, 30)]


@pytest.mark.parametrize("label", [
    "שנה (2026) טובה", "צפון (א) דרום", "שנה [2026] טובה", "ספר {כאן} שם",
    "מספר (א) ועוד (ב) היום", "א (2026 [15]) סוף", "שלום (PDF) סוף",
    "דו״ח (A-12) תאריך", "ספר (ABC 2026) כתוב", "עברית (עם 2026) כאן",
    "שנה (א) ו[ב] ו{ג}", "(שלום) עולם", "שלום (שנה)", "سنة (2026)",
    "مصر (سنة) مصر", "رقم (١٢٣٤) مصر", "ABC (שלום) world",
])
def test_mirrored_brackets_in_mixed_script_pdf(label):
    output = BytesIO()
    with Converter(stream=source(label)) as pdf:
        pdf.convert(output)
    assert words(Document(output)) == label


@pytest.mark.parametrize("value", [
    "אב(ג)ד", "אב)ג", "אב)ג(ד]", "אב)ג[ד", "אב)(ד", "אב) ג(ד",
    "אב)ג (ד", "אב(ג)ד]ה[", "A)B(C", "אב<ג>ד",
])
def test_correct_or_ambiguous_pairs_stay_unchanged(value):
    row = line(value, [200 - 5*i for i in range(len(value))])
    result, = logical_lines([row])
    assert text(result) == value


@pytest.mark.parametrize("case", ["different row", "no origin", "coincident", "vertical", "rotated"])
def test_brackets_need_horizontal_evidence(case):
    row = line("א)ב(ג", [40, 35, 30, 25, 20])
    chars = row["spans"][0]["chars"]
    if case == "different row":
        chars[1]["origin"] = (35, 35)
    elif case == "no origin":
        del chars[3]["origin"]
    elif case == "coincident":
        chars[3]["origin"] = chars[1]["origin"]
        chars[2]["origin"] = chars[1]["origin"]
    elif case == "vertical":
        row["wmode"] = 1
    else:
        row["dir"] = (0, 1)
    result, = logical_lines([row])
    assert text(result) == "א)ב(ג"


def test_paired_brackets_keep_positions_and_styles_across_fragments():
    first = line("א)ב", [35, 30, 25])
    second = line("(ג", [20, 15])
    second["spans"][0]["flags"] = 16
    other = line("ד]ה[ו", [55, 50, 45, 40, 35], baseline=55)
    row, following = logical_lines([first, second, other])
    assert text(row) == "א(ב)ג"
    assert text(following) == "ד[ה]ו"
    before, after = row["spans"]
    assert before["chars"][1]["origin"] == (30, 30)
    assert after["chars"][0]["origin"] == (20, 30) and after["flags"] == 16
