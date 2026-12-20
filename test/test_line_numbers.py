"""Keep manuscript line numbers out of editable sentences."""

from io import BytesIO
import json

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter


def manuscript(*, starts=(58,), count=6, combined=False, ruled=False, gap=18, skip=False, y=65):
    with fitz.open() as pdf:
        for start in starts:
            page = pdf.new_page(width=400, height=310)
            if ruled:
                for x in [15, 50, 370]:
                    page.draw_line((x, y - 14), (x, y + 6 * 19 - 14))
                for i in range(7):
                    page.draw_line((15, y + i * 19 - 14), (370, y + i * 19 - 14))
            for i in range(count):
                label = str((start or 0) + i + int(skip and i >= 2))
                body = f"The survey covers several regions near station {chr(65 + i)}."
                if combined:
                    page.insert_text((25, y + i * 19), f"{label}         {body}", fontname="cour", fontsize=10)
                else:
                    if start is not None:
                        width = fitz.get_text_length(label, fontname="hebo", fontsize=9)
                        page.insert_text((40 - width, y + i * 19), label, fontname="hebo", fontsize=9)
                    page.insert_text((40 + gap, y + i * 19), body, fontsize=11)
        return pdf.tobytes()


@pytest.mark.parametrize("combined", [True, False])
@pytest.mark.parametrize("mode", ["direct", "batched", "workers", "saved"])
def test_word_numbers_separate_from_prose(combined, mode, tmp_path):
    data = manuscript(combined=combined, starts=(58, 64))
    path = tmp_path / "review.docx"
    opts = {"line_numbers": "word", "page_bookmarks": True}
    with Converter(stream=data) as cv:
        if mode == "batched":
            cv.convert_batched(path, batch_size=1, **opts)
        elif mode == "saved":
            cv.parse(line_numbers="word")
            saved = json.loads(json.dumps(cv.store()))
            assert [p["line_number_start"] for p in saved["pages"]] == [58, 64]
            with Converter(stream=data) as new:
                new.restore(saved)
                new.make_docx(path, page_bookmarks=True)
        else:
            cv.convert(path, multi_processing=mode == "workers", cpu_count=2, **opts)
    doc = Document(path)
    assert len(doc.sections) == 2
    assert not doc.tables
    body = doc.element.body
    assert body.xpath(".//w:bookmarkStart/@w:name") == ["PdfPage1", "PdfPage2"]
    assert body.xpath(".//w:lnNumType/@w:start") == ["57", "63"]
    assert body.xpath(".//w:lnNumType/@w:countBy") == ["1", "1"]
    assert body.xpath(".//w:lnNumType/@w:restart") == ["newSection", "newSection"]
    assert doc.paragraphs[0].text.startswith("The survey")
    assert body.xpath("./w:p[w:pPr/w:sectPr]/w:pPr/w:suppressLineNumbers")
    text = "".join(body.xpath(".//w:t/text()"))
    assert not any(c.isdigit() for c in text)
    for letter in "ABCDEF":
        assert text.count(f"station {letter}.") == 2


def test_only_number_detected_sections_and_keep_plain_text(tmp_path):
    source = manuscript(starts=(None, 8, 14, None))
    path = tmp_path / "mixed.docx"
    with Converter(stream=source) as cv:
        cv.convert(path, line_numbers="word")
    doc = Document(path)
    assert [s._sectPr.xpath("./w:lnNumType/@w:start") for s in doc.sections] == [[], ["7"], ["13"], []]
    assert len(doc.element.body.xpath("./w:p[.//w:t]/w:pPr/w:suppressLineNumbers")) == 2
    assert sum(p.text.count("The survey") for p in doc.paragraphs) == 24


@pytest.mark.parametrize("mode", ["off", "remove"])
def test_remove_without_replacing_or_leave_inline_by_default(mode):
    result = BytesIO()
    with Converter(stream=manuscript()) as cv:
        cv.convert(result, **({"line_numbers": mode} if mode != "off" else {}))
        assert "line_number_start" not in cv.store()["pages"][0]
    body = Document(result).element.body
    assert not body.xpath(".//w:lnNumType | .//w:suppressLineNumbers")
    text = "".join(body.xpath(".//w:t/text()"))
    assert text.count("The survey") == 6
    for i in range(58, 64):
        assert (str(i) in text) == (mode == "off")


@pytest.mark.parametrize("case", [
    {"count": 2}, {"skip": True}, {"ruled": True}, {"gap": 4}, {"starts": (32769,)},
])
def test_retain_nonmatching_rows(case):
    result = BytesIO()
    with Converter(stream=manuscript(**case)) as cv:
        cv.convert(result, line_numbers="word")
    body = Document(result).element.body
    assert not body.xpath(".//w:lnNumType")
    assert str(case.get("starts", [58])[0]) in "".join(body.xpath(".//w:t/text()"))


@pytest.mark.parametrize("value", [True, None, "yes", 123])
def test_invalid_modes(value):
    with Converter(stream=manuscript()) as cv:
        with pytest.raises(ValueError, match="line_numbers"):
            cv.parse(line_numbers=value)


@pytest.mark.parametrize("value", [0, True, 32769, "1"])
def test_reject_malformed_starts_before_restore(value):
    with Converter(stream=manuscript()) as cv:
        cv.parse(line_numbers="word")
        saved = cv.store()
        saved["pages"][0]["line_number_start"] = value
        with pytest.raises(ValueError, match="line_number_start"):
            cv.restore(saved)
        assert cv.pages[0].line_number_start == 58
