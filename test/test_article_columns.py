"""Article columns keep their reading order, including around interrupted rules."""

from io import BytesIO
import json

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter


def _article(count, *, rules=False, rows=12, numbers=False, footer=True):
    with fitz.open() as doc:
        page = doc.new_page(width=60 + count * 168, height=360)
        page.insert_text((30, 32), "An introduction that spans the columns in this report", fontsize=13)
        for i in range(count):
            x = 30 + 168 * i
            for j in range(rows):
                if j == 5 and i == 1:
                    continue
                label = f"Column {i} entry number {j:02d} here."
                if j == 3:
                    label = f"End {i}."
                if numbers:
                    label = f"1234567890123456789012345{i}{j:02d}"
                page.insert_text((x, 80 + j * 14), label, fontsize=10)
            if rules and i:
                page.draw_line((x - 10, 70), (x - 10, 126), width=.5)
                page.draw_line((x - 10, 158), (x - 10, 239), width=.5)
        if footer:
            page.insert_text((30, 285), "Closing notes that return to full width after the last column.", fontsize=12)
        return doc.tobytes()


@pytest.mark.parametrize("count,rules", [(3, False), (3, True), (2, True)])
@pytest.mark.parametrize("restore", [False, True])
def test_body_text_follows_column_order(count, rules, restore):
    source = _article(count, rules=rules)
    out = BytesIO()
    with Converter(stream=source) as cv:
        cv.parse()
        sections = cv.pages[0].sections
        assert [s.num_cols for s in sections] == [1, count, 1]
        assert sections[1].separator == rules
        if restore:
            data = json.loads(json.dumps(cv.store()))
            with Converter(stream=source) as other:
                other.restore(data)
                other.make_docx(out)
        else:
            cv.make_docx(out)
    body = Document(out).element.body
    assert len(body.xpath(f'.//w:cols[@w:num="{count}"]')) == 1
    assert len(body.xpath('.//w:br[@w:type="column"]')) == count - 1
    assert body.xpath('.//w:cols/@w:sep') == (["1"] if rules else [])
    labels = [
        f"Column {i} entry number {j:02d} here." if j != 3 else f"End {i}."
        for i in range(count)
        for j in range(12)
        if not (i == 1 and j == 5)
    ]
    text = "".join(body.xpath(".//w:t/text()"))
    assert all(text.count(label) == 1 for label in labels)
    positions = [text.index(label) for label in ["An introduction", *labels, "Closing notes"]]
    assert positions == sorted(positions)


@pytest.mark.parametrize("arguments", [{"numbers": True}, {"numbers": True, "rules": True}, {"rows": 2}])
def test_three_aligned_labels_are_insufficient_evidence(arguments):
    with Converter(stream=_article(3, **arguments)) as cv:
        cv.parse()
        assert all(section.num_cols == 1 for section in cv.pages[0].sections)


def test_existing_layout_without_separator_key():
    with Converter(stream=_article(2, rules=True, footer=False)) as cv:
        cv.parse()
        raw = cv.store()
        for section in raw["pages"][0]["sections"]:
            section.pop("separator")
        cv.restore(raw)
        assert all(not section.separator for section in cv.pages[0].sections)
