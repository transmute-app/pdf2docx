"""Page counters can be centered in the corners of a decorated report."""

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter


def corner_numbers(*, height=None, number=True, shift=False):
    with fitz.open() as pdf:
        for i in range(8):
            page = pdf.new_page(width=400, height=510)
            if height:
                picture = fitz.Pixmap(fitz.csRGB, (0, 0, 80, 100), False)
                picture.clear_with(222)
                page.insert_image((0, 0, 400, height), pixmap=picture, keep_proportion=False)
            for row in range(14):
                page.insert_text((48, 84 + row * 19), f"Station record for row {row}.")
            label = "Quarterly report"
            x = 62 if i % 2 else 338 - fitz.get_text_length(label, fontsize=10)
            page.insert_text((x, 486), label, fontsize=10)
            if number:
                counter = str(96 + i)
                center = 34 if i % 2 else 366
                if shift and i >= 4:
                    center += 18 if i % 2 == 0 else -18
                left = center - fitz.get_text_length(counter, fontsize=10) / 2
                page.insert_text((left, 486), counter, fontsize=10)
        return pdf.tobytes()


@pytest.mark.parametrize("height", [None, 500])
@pytest.mark.parametrize("mode", ["word", "remove"])
def test_center_is_stable_across_the_hundredth_page(height, mode, tmp_path):
    target = tmp_path / "report.docx"
    with Converter(stream=corner_numbers(height=height)) as cv:
        cv.convert_batched(target, batch_size=2, headers_footers=mode)
    doc = Document(target)
    assert len(doc.sections) == 8
    body = doc.element.body
    text = "".join(body.xpath(".//w:t/text()"))
    assert "Quarterly report" not in text
    assert text.count("Station record") == 8 * 14
    assert len(body.xpath(".//w:drawing")) == (8 if height else 0)
    for i, section in enumerate(doc.sections):
        expected = [str(96 + i), "Quarterly report"]
        if i % 2 == 0:
            expected.reverse()
        assert section.footer.paragraphs[0].text == ("\t".join(expected) if mode == "word" else "")


@pytest.mark.parametrize("opts", [
    {"height": 500, "number": False},
    {"height": 480},
    {"shift": True},
])
def test_do_not_lift_unconfirmed_labels_or_diagram_text(opts):
    with Converter(stream=corner_numbers(**opts)) as cv:
        cv.parse(headers_footers="word")
        assert all(not p.running for p in cv.pages)


@pytest.mark.parametrize("counter_first", [False, True])
@pytest.mark.parametrize(("stretch", "scale", "expected"), [
    (1.0, 1.0, None),
    (0.66, 1.0, 81),
    (0.66, 0.78, 78),
    (0.66, 1.05, 105),
])
def test_protect_tab_gap_for_a_condensed_title(counter_first, stretch, scale, expected, tmp_path):
    title = "Annual review of electricity production"
    x = 60 if counter_first else 32
    origin = fitz.Point(x, 475)
    counter_x = 34 if counter_first else x + fitz.get_text_length(title, fontsize=11) * stretch + 15
    with fitz.open() as pdf:
        for i in range(3):
            page = pdf.new_page(width=400, height=500)
            page.insert_text((34, 100), f"Body {i}")
            page.insert_text(origin, title, fontsize=11, morph=(origin, fitz.Matrix(stretch, 1)))
            page.insert_text((counter_x, 475), str(i + 1), fontsize=10)
        data = pdf.tobytes()
    target = tmp_path / "titles.docx"
    with Converter(stream=data) as cv:
        cv.convert(target, headers_footers="word", text_scale=scale)
    for i, section in enumerate(Document(target).sections):
        paragraph = section.footer.paragraphs[0]
        parts = [str(i + 1), title]
        assert paragraph.text == "\t".join(parts if counter_first else parts[::-1])
        run = next(run for run in paragraph.runs if run.text == title)
        assert run._r.xpath(".//w:w/@w:val") == ([] if expected is None else [str(expected)])
