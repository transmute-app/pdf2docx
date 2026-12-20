"""Place repeated labels in native Word headers and footers."""

from docx.enum.text import WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt

from ..common.docx import reset_paragraph_format


def _border(paragraph, rule):
    borders = OxmlElement("w:pBdr")
    props = paragraph._p.get_or_add_pPr()
    props.insert_element_before(borders, "w:tabs", "w:autoSpaceDE", "w:spacing")
    line = OxmlElement("w:top" if rule["above"] else "w:bottom")
    line.set(qn("w:val"), "single")
    line.set(qn("w:sz"), str(max(2, min(96, round(8 * rule["width"])))))
    line.set(qn("w:color"), f'{rule["color"]:06X}')
    line.set(qn("w:space"), str(min(31, max(0, round(rule["gap"])))))
    borders.append(line)


def _write_row(paragraph, row, page, rule):
    left, right = page.margin[:2]
    height = max(line.bbox.height for line in row)
    # Word's built-in Header and Footer styles contain fixed tab stops.
    paragraph.style = "Normal"
    fmt = reset_paragraph_format(paragraph, line_spacing=Pt(height))
    fmt.left_indent = Pt(row[0].bbox.x0 - left)
    fmt.right_indent = Pt(min(0, page.width - right - row[-1].bbox.x1 - 3))
    if rule:
        fmt.left_indent = Pt(rule["left"] - left)
        fmt.first_line_indent = Pt(row[0].bbox.x0 - rule["left"])
        right_edge = max(row[-1].bbox.x1 + 3, rule["right"])
        fmt.right_indent = Pt(page.width - right - right_edge)
        _border(paragraph, rule)
    for i, line in enumerate(row):
        if i:
            if i == len(row) - 1:
                fmt.tab_stops.add_tab_stop(Pt(line.bbox.x1 - left), WD_TAB_ALIGNMENT.RIGHT)
            else:
                fmt.tab_stops.add_tab_stop(Pt(line.bbox.x0 - left))
            paragraph.add_run().add_tab()
        line.make_docx(paragraph)


def write_running_text(page, document, section):
    """Each PDF page keeps its literal numbering, including partial exports."""
    part = document.part
    previous = getattr(part, "_pdf2docx_running", {})
    current = {}
    for role in ("header", "footer"):
        row = page.running.get(role)
        if row is None:
            if role in previous:
                # Break inheritance so a blank or unmatched page stays blank.
                getattr(section, role).is_linked_to_previous = False
            continue
        distance = min(line.bbox.y0 if role == "header" else page.height - line.bbox.y1
                       for line in row)
        setattr(section, f"{role}_distance", Pt(max(distance, 0)))
        rule = page.running_rules.get(role)
        key = ([line.store() for line in row], page.margin[:2], rule)
        current[role] = key
        if previous.get(role) == key:
            continue
        area = getattr(section, role)
        area.is_linked_to_previous = False
        _write_row(area.paragraphs[0], row, page, rule)
    part._pdf2docx_running = current
