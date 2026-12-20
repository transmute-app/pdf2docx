"""Keep long rotated page labels out of article columns and inferred tables."""

from io import BytesIO
import json

from docx import Document
import pymupdf as fitz
import pytest

from pdf2docx import Converter


LABEL = "Science archive, Proceedings 2026"


def article(*, rotation=90, side="left", ruled=False, rows=14, short=False):
    with fitz.open() as pdf:
        page = pdf.new_page(width=456, height=360)
        x = {"left": 26, "right": 428, "center": 229}[side]
        y = 241 if rotation == 90 else 54
        label = "Text" if short else LABEL
        page.insert_text((x, y), label, fontsize=11, rotate=rotation)
        if ruled:
            page.draw_rect((5, 20, 42, 295), width=0.8)
        for left, name in ((50, "First"), (238, "Other")):
            for row in range(rows):
                page.insert_text((left, 60 + 14 * row),
                                 f"{name} column, example number {row:02}.", fontsize=10)
        return pdf.tobytes()


@pytest.mark.parametrize("rotation,side,direction", [(90, "left", "btLr"), (270, "right", "tbRl")])
@pytest.mark.parametrize("mode", ["direct", "layout", "batched", "worker"])
def test_preserve_vertical_identifier_outside_the_body(tmp_path, rotation, side, direction, mode):
    path = tmp_path / "paper.pdf"
    path.write_bytes(article(rotation=rotation, side=side))
    target = tmp_path / "paper.docx"
    with Converter(path) as converter:
        if mode == "layout":
            converter.parse()
            assert [section.num_cols for section in converter.pages[0].sections] == [2]
            layout = json.loads(json.dumps(converter.store()))
            with Converter(path) as restored:
                restored.restore(layout)
                restored.make_docx(target)
        elif mode == "batched":
            converter.convert_batched(target)
        else:
            converter.convert(target, multi_processing=mode == "worker", cpu_count=1)
            assert converter.pages[0].margin_labels[0].parent is None
            assert not converter.pages[0].margin_labels[0].spans[0].chars
        assert not converter.extract_tables(extract_stream_table=True)
    document = Document(target)
    root = document.element.body
    assert root.xpath(".//w:pPr/w:textDirection/@w:val") == [direction]
    assert root.xpath(".//w:framePr/@w:vAnchor") == ["page"]
    assert root.xpath(".//w:framePr/@w:wrap") == ["none"]
    assert root.xpath(".//w:p[w:pPr/w:framePr]/w:r/w:t/text()") == [LABEL]
    assert root.xpath(".//w:cols/@w:num") == ["2"]
    assert not document.tables
    text = "".join(root.xpath(".//w:t/text()"))
    assert text.count(LABEL) == 1
    assert text.index("First column, example number 13.") < text.index("Other column, example number 00.")


@pytest.mark.parametrize("options", [{"ruled": True}, {"side": "center"}, {"short": True}, {"rows": 2}])
def test_do_not_move_ordinary_rotated_text(options):
    with Converter(stream=article(**options)) as converter:
        converter.parse()
        layout = converter.store()
        assert "margin_labels" not in layout["pages"][0]
        assert ("Text" if options.get("short") else "Science archive") in str(layout)


def test_malformed_label_list_is_rejected_before_replacing_layout():
    with Converter(stream=article()) as converter:
        converter.parse()
        data = converter.store()
        data["pages"][0]["margin_labels"] = "wrong type"
        with pytest.raises(ValueError, match="margin_labels"):
            converter.restore(data)
        out = BytesIO()
        converter.make_docx(out)
    assert Document(out).paragraphs[0].text == LABEL
