"""Internal PDF page destinations become native Word bookmarks (upstream #242)."""

from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

from docx import Document
from docx.oxml.ns import qn
import pymupdf as fitz
import pytest

from pdf2docx import Converter, Page
from pdf2docx.common.share import RectType
from pdf2docx.page.RawPageFitz import RawPageFitz
from pdf2docx.shape.Shapes import Shapes


def cross_references():
    with fitz.open() as pdf:
        for _ in range(4):
            pdf.new_page(width=400, height=500)

        def jump(page, point, label, target):
            page.insert_text(point, label, fontsize=13)
            page.insert_link({"kind": fitz.LINK_GOTO, "from": page.search_for(label)[0],
                              "page": target, "to": fitz.Point(40, 40)})

        page = pdf[0]
        jump(page, (40, 50), "Read more", 2)
        jump(page, (40, 95), "Jump to table", 2)
        jump(page, (40, 140), "Blank leaf", 1)
        jump(page, (40, 185), "Last leaf", 3)
        page.insert_text((40, 230), "Website", fontsize=13)
        page.insert_link({"kind": fitz.LINK_URI, "from": page.search_for("Website")[0],
                          "uri": "https://example.org"})

        page = pdf[2]
        for x in (40, 180, 320):
            page.draw_line((x, 40), (x, 130))
        for y in (40, 85, 130):
            page.draw_line((40, y), (320, y))
        jump(page, (50, 65), "Back", 0)
        page.insert_text((200, 65), "Value")
        page.insert_text((50, 110), "Total")
        page.insert_text((200, 110), "45")
        return pdf.tobytes()


def destinations(doc):
    body = doc.element.body
    links = body.xpath(".//w:hyperlink[@w:anchor]")
    starts = body.xpath(".//w:bookmarkStart")
    names = [el.get(qn("w:name")) for el in starts]
    assert len(names) == len(set(names))
    assert set(names) == {el.get(qn("w:anchor")) for el in links}
    assert all(el.get(qn("r:id")) is None for el in links)
    assert all(el.getparent().tag == qn("w:p") for el in links + starts)
    assert all(el.getnext().tag == qn("w:bookmarkEnd") and
               el.getnext().get(qn("w:id")) == el.get(qn("w:id")) for el in starts)
    assert len(starts) == len(body.xpath(".//w:bookmarkEnd"))
    return {"".join(node.text for node in link.iter(qn("w:t"))): link.get(qn("w:anchor"))
            for link in links}


@pytest.mark.parametrize("mode", ["regular", "saved", "batched", "workers"])
def test_internal_and_external_links(tmp_path, mode):
    output = tmp_path / f"{mode}.docx"
    with Converter(stream=cross_references()) as pdf:
        if mode == "saved":
            pdf.parse()
            pdf.serialize(tmp_path / "layout.json")
            pdf.deserialize(tmp_path / "layout.json")
            pdf.make_docx(output)
        elif mode == "batched":
            pdf.convert_batched(output, batch_size=1)
        else:
            pdf.convert(output, multi_processing=mode == "workers", cpu_count=2)
    doc = Document(output)
    assert len(doc.sections) == 4
    assert len(doc.tables) == 1
    assert destinations(doc) == {
        "Read more": "PdfPage3", "Jump to table": "PdfPage3", "Back": "PdfPage1",
        "Blank leaf": "PdfPage2", "Last leaf": "PdfPage4",
    }
    assert [item.target_ref for item in doc.part.rels.values() if item.is_external] == [
        "https://example.org"
    ]
    assert doc.tables[0]._tbl.xpath(".//w:hyperlink/@w:anchor") == ["PdfPage1"]


@pytest.mark.parametrize("pages, expected", [
    ([0], {}),
    ([2], {}),
    ([0, 2], {"Read more": "PdfPage3", "Jump to table": "PdfPage3", "Back": "PdfPage1"}),
])
def test_selection_does_not_create_broken_bookmarks(pages, expected):
    output = BytesIO()
    with Converter(stream=cross_references()) as pdf:
        pdf.convert(output, pages=pages)
    doc = Document(output)
    assert destinations(doc) == expected
    text = "".join(doc.element.body.xpath(".//w:t/text()"))
    if 0 in pages:
        assert "Last leaf" in text and "Read more" in text
    if 2 in pages:
        assert "Back" in text


def test_rebuild_after_render_failure_uses_only_completed_pages(monkeypatch):
    render = Page.make_docx

    def fail(self, document):
        render(self, document)
        if self.id == 2:
            raise ValueError("incomplete table")

    monkeypatch.setattr(Page, "make_docx", fail)
    output = BytesIO()
    with Converter(stream=cross_references()) as pdf:
        pdf.convert(output, ignore_page_error=True)
        assert pdf.skipped_pages == (2,)
    assert destinations(Document(output)) == {"Blank leaf": "PdfPage2", "Last leaf": "PdfPage4"}


def test_unknown_or_invalid_targets_are_ignored():
    data = [{"kind": fitz.LINK_GOTO, "page": page} for page in (None, -1, "1", False)]
    data.extend([{"kind": fitz.LINK_GOTOR}, {"kind": fitz.LINK_LAUNCH}])
    page = SimpleNamespace(page_engine=SimpleNamespace(get_links=lambda: data))
    assert RawPageFitz._preprocess_hyperlinks(page, []) == []


def test_internal_target_survives_shape_restore():
    shape = {"type": RectType.HYPERLINK.value, "target_page": 0, "bbox": (10, 10, 60, 30)}
    stored = Shapes().restore([shape]).store()
    assert Shapes().restore(stored).hyperlinks[0].destination == {"target_page": 0}


def test_named_citations_in_existing_sample():
    source = Path(__file__).parent / "samples" / "demo-issue-340.pdf"
    output = BytesIO()
    with Converter(source) as pdf:
        pdf.convert(output, pages=[0])
    doc = Document(output)
    assert set(destinations(doc).values()) == {"PdfPage1"}
    assert len(doc.element.body.xpath(".//w:hyperlink[@w:anchor]")) >= 2


def page_boundaries(doc):
    body = doc.element.body
    starts = body.xpath(".//w:bookmarkStart")
    ends = body.xpath(".//w:bookmarkEnd")
    assert len(starts) == len(ends)
    assert all(tag.getparent().tag == qn("w:p") for tag in starts)
    assert all(start.getnext() is end for start, end in zip(starts, ends, strict=True))
    assert all(start.get(qn("w:id")) == end.get(qn("w:id")) for start, end in zip(starts, ends, strict=True))
    return [item.get(qn("w:name")) for item in starts]


def plain_pdf():
    with fitz.open() as doc:
        for index in range(6):
            page = doc.new_page(width=320, height=300)
            if index % 2 == 1 and index != 5:
                page.insert_text((35, 45), f"Leaf {index + 1}")
        return doc.tobytes()


@pytest.mark.parametrize("mode", ["direct", "batch", "worker", "saved"])
@pytest.mark.parametrize("pages", [None, [0, 1, 3, 5], [2, 4, 5], [5]])
def test_source_page_markers_including_blank_pages(tmp_path, mode, pages):
    data = plain_pdf()
    out = tmp_path / "marked.docx"
    with Converter(stream=data) as pdf:
        if mode == "batch":
            pdf.convert_batched(out, pages=pages, page_bookmarks=True, batch_size=2)
        elif mode == "saved":
            pdf.parse(pages=pages)
            with Converter(stream=data) as other:
                other.restore(pdf.store())
                other.make_docx(out, page_bookmarks=True)
        else:
            pdf.convert(out, pages=pages, page_bookmarks=True, multi_processing=mode == "worker", cpu_count=2)
    doc = Document(out)
    indexes = range(6) if pages is None else pages
    assert page_boundaries(doc) == [f"PdfPage{i + 1}" for i in indexes]
    assert len(doc.sections) == len(indexes)
    assert not doc.element.body.xpath(".//w:br[@w:type='page']")
    assert [p.text for p in doc.paragraphs if p.text] == [
        f"Leaf {i + 1}" for i in indexes if i in (1, 3)
    ]


def test_page_bookmarks_share_targets_with_links_and_tables():
    out = BytesIO()
    with Converter(stream=cross_references()) as pdf:
        pdf.convert(out, page_bookmarks=True)
    doc = Document(out)
    assert page_boundaries(doc) == ["PdfPage1", "PdfPage2", "PdfPage3", "PdfPage4"]
    assert list(destinations(doc).values()).count("PdfPage3") == 2


def test_optional_markers_only_name_successfully_rendered_pages(monkeypatch):
    make = Page.make_docx

    def fail(page, document):
        make(page, document)
        if page.id == 1:
            raise ValueError("incomplete")

    monkeypatch.setattr(Page, "make_docx", fail)
    out = BytesIO()
    with Converter(stream=plain_pdf()) as pdf:
        pdf.convert(out, pages=[0, 1, 3], page_bookmarks=True, ignore_page_error=True)
        assert pdf.skipped_pages == (1,)
    doc = Document(out)
    assert page_boundaries(doc) == ["PdfPage1", "PdfPage4"]
    assert len(doc.sections) == 2


def test_unlinked_pages_have_no_bookmarks_by_default():
    output = BytesIO()
    with Converter(stream=plain_pdf()) as pdf:
        pdf.convert(output)
        with pytest.raises(TypeError, match="page_bookmarks"):
            pdf.make_docx(BytesIO(), page_bookmarks=1)
    assert not page_boundaries(Document(output))
