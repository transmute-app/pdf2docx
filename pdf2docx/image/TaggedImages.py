"""Read alternate text for pictures with an unambiguous PDF structure tag."""

from collections import Counter

from pymupdf import mupdf

from .ContentStream import marked_images
from ..common.constants import xml_text


def _description(parents, mcid, page_xref):
    """Check both directions of the marked-content to structure-element link."""
    if mcid >= mupdf.pdf_array_len(parents):
        return ""
    element = mupdf.pdf_array_get(parents, mcid)
    if not mupdf.pdf_is_dict(element):
        return ""
    page = mupdf.pdf_to_num(mupdf.pdf_dict_gets(element, "Pg"))
    child = mupdf.pdf_dict_gets(element, "K")
    if mupdf.pdf_is_array(child):
        if mupdf.pdf_array_len(child) != 1:
            return ""
        child = mupdf.pdf_array_get(child, 0)
    if mupdf.pdf_is_dict(child):
        # A marked-content reference can specify its own page or a form
        # stream. We only match paint operators in the page contents.
        if not mupdf.pdf_is_null(mupdf.pdf_dict_gets(child, "Stm")):
            return ""
        page = mupdf.pdf_to_num(mupdf.pdf_dict_gets(child, "Pg")) or page
        child = mupdf.pdf_dict_gets(child, "MCID")
    if page != page_xref or not mupdf.pdf_is_int(child) or mupdf.pdf_to_int(child) != mcid:
        return ""
    for key in ("Alt", "ActualText"):
        value = mupdf.pdf_dict_gets(element, key)
        if mupdf.pdf_is_string(value):
            text = xml_text(mupdf.pdf_to_text_string(value)).strip()
            if text:
                return text
    return ""


def image_descriptions(page, items, placements):
    """Map one-off page XObjects to their own Alt or ActualText value."""
    if not items:
        return {}
    doc = page.parent
    try:
        kind, index = doc.xref_get_key(page.xref, "StructParents")
        if kind != "int":
            return {}
        # Use MuPDF's number-tree lookup for both direct arrays and Kids,
        # including sparse entries. TextPage image blocks omit these fields.
        pdf = mupdf.pdf_document_from_fz_document(doc.this)
        tree = mupdf.pdf_trailer(pdf)
        for key in ("Root", "StructTreeRoot", "ParentTree"):
            tree = mupdf.pdf_dict_gets(tree, key)
        parents = mupdf.pdf_lookup_number(tree, int(index))
        if not mupdf.pdf_is_array(parents):
            return {}
        count = Counter(p.resource[0] for p in placements if p.resource)
        names = {item[7].encode(): item[0] for item in items if not item[-1] and count[item[0]] == 1}
        if not names:
            return {}
        descriptions = {}
        for name, mcid in marked_images(page.read_contents()):
            if name in names:
                text = _description(parents, mcid, page.xref)
                if text:
                    descriptions[names[name]] = text
        return descriptions
    except (AttributeError, TypeError, ValueError, OverflowError, RuntimeError, mupdf.FzErrorBase):
        # Missing or damaged optional metadata must not discard the picture.
        return {}
