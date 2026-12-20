"""Render pages with optional table filtering and continuation across pages."""

from copy import copy

from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from ..common.docx import finish_line_numbering, resolve_page_links
from ..errors import ConversionException
from ..layout.Column import Column
from ..layout.Section import Section
from ..page.Page import Page
from .continuation import table_edge
from .extract import selected_tables


def _tables_page(page, include_stream):
    """Lay out a flat reading-order copy without changing the parsed source."""
    view = Page(id=page.id, width=page.width, height=page.height, margin=page.margin)
    target = Column().update_bbox(view.working_bbox)
    for section in page.sections:
        for column in section:
            for blocks, index in selected_tables(column.blocks, include_stream):
                # Reuse the native rows, merged cells, nested content and images.
                # Only the outer positioning of each table needs to change.
                placed = copy(blocks[index])
                placed.left_space = 0
                placed.before_space = 6 if target.blocks else 0
                target.blocks.append(placed)
    if not target.blocks:
        return None
    view.sections.append(Section(columns=[target]))
    return view


def finish_document(document, options):
    """Reject an empty tables-only export before replacing the destination."""
    if options["tables_only"] and not document.tables:
        raise ConversionException("No matching tables on the selected pages.")
    resolve_page_links(document, page_bookmarks=options["page_bookmarks"])
    finish_line_numbering(document)


def _adjacent_table(separator, remove, *, before):
    # Only remove empty paragraphs that position the tables. In particular,
    # a paragraph containing a picture or a text run is never disposable.
    for node in separator.itersiblings(preceding=before):
        if node.tag == qn("w:tbl"):
            return node
        if node.tag != qn("w:p") or any(child.tag != qn("w:pPr") for child in node):
            break
        remove.append(node)
    return None


def _merge(document, page_id, repeat):
    """Remove just the page boundary between two adjacent Word tables.

    Use the native rows, with all their cell styles, merges, nested tables,
    links and image relationships. The first section controls reflow.
    """
    starts = document.part._pdf2docx_page_starts
    separator = starts[page_id]
    remove = [separator]
    previous = _adjacent_table(separator, remove, before=True)
    following = _adjacent_table(separator, remove, before=False)
    if previous is None or following is None:
        return False

    # A PDF link to the continuation should land on its first new row.
    starts[page_id] = previous[-1]
    if repeat:
        properties = previous.find(qn("w:tr")).get_or_add_trPr()
        if properties.find(qn("w:tblHeader")) is None:
            properties.append(OxmlElement("w:tblHeader"))
    for row in following.tr_lst[int(repeat):]:
        previous.append(row)

    body = document.element.body
    body.replace(body.sectPr, separator.pPr.sectPr)
    for node in remove:
        body.remove(node)
    body.remove(following)
    return True


def render_page(page, document, options):
    """Preserve normal page rendering, then optionally connect boundary rows."""
    output = _tables_page(page, options["extract_stream_table"]) if options["tables_only"] else page
    if output is None:
        return
    output.make_docx(document)
    # Match continuations against the original page. Removing a caption or
    # paragraph must not make two independent grids appear adjacent.
    if not options["join_tables"]:
        return
    part = document.part
    previous, header = getattr(part, "_pdf2docx_table_tail", (None, None))
    # Floating objects and section-specific content need their page anchors.
    if (page.float_images or page.margin_labels or page.header or page.footer
            or len(page.sections) != 1 or page.sections[0].num_cols != 1):
        part._pdf2docx_table_tail = None, None
        return

    first = table_edge(page, first=True) if previous else None
    last = table_edge(page, first=False)
    joined = False
    if first and first.follows(previous, header):
        joined = _merge(document, page.id, bool(header and first.header == header))
    if not joined or len(page.sections[0][0].blocks) > 1:
        header = last.header if last else None
    part._pdf2docx_table_tail = last, header
