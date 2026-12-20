'''docx operation methods based on ``python-docx``.'''

import json
from pathlib import Path
from typing import BinaryIO

from docx.shared import Pt
from docx.section import Section
from docx.text.paragraph import Paragraph
try:
    # python-docx <= 0.8.11 or python-docx > 1.0.0
    from docx.oxml import OxmlElement, parse_xml, register_element_cls
except ImportError:
    # python-docx >= 1.0.0
    from docx.oxml.parser import OxmlElement, parse_xml, register_element_cls
from docx.oxml.ns import qn, nsdecls
from docx.oxml.shape import CT_Picture
from docx.oxml.xmlchemy import BaseOxmlElement, OneAndOnlyOne
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_COLOR_INDEX
from docx.table import _Cell
from docx.image.image import Image as DocxImage
from docx.parts.image import ImagePart
from docx.opc.packuri import PackURI
from docx.opc.constants import RELATIONSHIP_TYPE
from .constants import MIN_LINE_SPACING
from .share import rgb24, rgb_value
from ..errors import checkpoint
from ..output import write_all


def save_staged_docx(document, output: Path | BinaryIO, directory: Path):
    """Finish the package before replacing a path or starting a stream copy."""
    staged = directory / "result.docx"
    document.save(str(staged))
    if not isinstance(output, Path):
        # Once a caller's stream accepts a byte we cannot roll it back.
        # Check cancellation before starting the final copy, as for replace().
        checkpoint()
        with staged.open("rb") as package:
            while chunk := package.read(256 * 1024):
                write_all(output, chunk)
        return
    if output.is_file():
        staged.chmod(output.stat().st_mode & 0o777)
    checkpoint()
    staged.replace(output)


# ---------------------------------------------------------
# section and paragraph
# ---------------------------------------------------------
def _property(parent, tag, *successors):
    """Return one Word property, inserting it in schema order when absent."""
    node = parent.find(qn(tag))
    if node is None:
        node = OxmlElement(tag)
        parent.insert_element_before(node, *successors)
    return node


def set_line_numbering(document, section, first):
    """Reset inherited numbering at each source page boundary."""
    props = section._sectPr
    if first is None:
        previous = props.find(qn("w:lnNumType"))
        if previous is not None:
            props.remove(previous)
        return
    document.part._pdf2docx_numbered_lines = True
    node = _property(props, "w:lnNumType", "w:pgNumType", "w:cols", "w:docGrid")
    # Word's start attribute counts how many numbers to skip before line one.
    node.set(qn("w:start"), str(first - 1))
    node.set(qn("w:countBy"), "1")
    node.set(qn("w:restart"), "newSection")


def finish_line_numbering(document):
    """Keep numbering off unnumbered sections, including in LibreOffice.

    Some readers apply line numbering to the entire document. Walk body
    paragraphs backwards because a section ends with its properties.
    """
    if not getattr(document.part, "_pdf2docx_numbered_lines", False):
        return
    body = document.element.body
    numbered = body.sectPr.find(qn("w:lnNumType")) is not None
    for paragraph in body.iterchildren(qn("w:p"), reversed=True):
        props = paragraph.pPr
        if props is not None and props.sectPr is not None:
            numbered = props.sectPr.find(qn("w:lnNumType")) is not None
        elif numbered:
            continue
        # Skip separator paragraphs as well, even on numbered pages.
        _property(paragraph.get_or_add_pPr(), "w:suppressLineNumbers", "w:tabs",
                  "w:autoSpaceDE", "w:autoSpaceDN", "w:bidi", "w:spacing",
                  "w:ind", "w:jc", "w:textDirection", "w:sectPr")


def set_equal_columns(section, num=2, space=0):
    """Set section column count and space. All the columns have same width.

    Args:
        section : ``python-docx`` Section instance.
        num (int): Column count. Defaults to 2.
        space (int, optional): Space between adjacent columns. Unit: Pt. Defaults to 0.
    """
    col = section._sectPr.xpath('./w:cols')[0]
    col.set(qn('w:num'), str(num))
    col.set(qn('w:space'), str(int(20*space))) # basic unit 1/20 Pt


def set_columns(section, width_list:list, space=0, *, separator=False):
    """Set section column count and space.

    Args:
        section : ``python-docx`` Section instance.
        width_list (list|tuple): Width of each column.
        space (int, optional): Space between adjacent columns. Unit: Pt.
        separator (bool): Draw a vertical rule between columns.
    
    Scheme::

        <w:cols w:num="2" w:space="0" w:equalWidth="0">
            <w:col w:w="2600" w:space="0"/>
            <w:col w:w="7632"/>
        </w:cols>
    """
    cols = section._sectPr.xpath('./w:cols')[0]

    # do nothing if only one column
    if len(width_list)==1:
        # recovery to default column setting in case previous section has multiple columns
        if len(cols)!=1: cols.clear()
        return

    # set multiple column properties
    # clear columns in advance because the latest column setting seems to be inherited
    cols.clear()
    cols.set(qn('w:num'), str(len(width_list)))
    cols.set(qn('w:equalWidth'), '0')
    if separator:
        cols.set(qn('w:sep'), '1')

    # insert column with width
    for w in width_list:
        e = OxmlElement('w:col')
        e.set(qn('w:w'), str(int(20*w)))
        e.set(qn('w:space'), str(int(20*space))) # basic unit 1/20 Pt
        cols.append(e)

def delete_paragraph(paragraph):
    '''Delete a paragraph.

    Reference:    
        https://github.com/python-openxml/python-docx/issues/33#issuecomment-77661907
    '''
    p = paragraph._element
    p.getparent().remove(p)
    paragraph._p = paragraph._element = None


def reset_paragraph_format(p, line_spacing:float=1.05):
    '''Reset paragraph format, especially line spacing.

    Two kinds of line spacing, corresponding to the setting in MS Office Word:

    * line_spacing=1.05: single or multiple
    * line_spacing=Pt(1): exactly
    
    Args:
        p (Paragraph): ``python-docx`` paragraph instance.
        line_spacing (float, optional): Line spacing. Defaults to 1.05.
    
    Returns:
        paragraph_format: Paragraph format.
    '''
    pf = p.paragraph_format
    pf.line_spacing = line_spacing # single by default
    pf.space_before = Pt(0)
    pf.space_after = Pt(0)
    pf.left_indent = Pt(0)
    pf.right_indent = Pt(0)
    pf.widow_control = True

    # Keep mixed-script spacing unchanged. These properties follow tab
    # stops and precede paragraph spacing in CT_PPrBase.
    props = p._p.get_or_add_pPr()
    for tag in ("w:autoSpaceDE", "w:autoSpaceDN"):
        _property(props, tag, "w:spacing").set(qn("w:val"), "0")

    return pf


def set_rtl_paragraph(paragraph):
    """Make paragraph indentation and alignment start on the right."""
    props = paragraph._p.get_or_add_pPr()
    _property(props, "w:bidi", "w:adjustRightInd", "w:snapToGrid", "w:spacing", "w:ind", "w:jc")


def add_margin_label(document, line, page_height):
    """Position an editable vertical paragraph in the page margin."""
    box = line.bbox
    upward = line.dir[1] < 0
    rtl = line.first_strong_direction == "rtl"
    # Allow room for rounded advances and for complex-script font fallback.
    # Fixed-height frames otherwise clip the last words of short credits.
    allowance = 0.2 if rtl else 0.03
    extra = min(allowance * box.height, max(0, box.y0 if upward else page_height - box.y1))
    top = box.y0 - extra if upward else box.y0
    paragraph = document.add_paragraph()
    fmt = reset_paragraph_format(paragraph, line_spacing=Pt(box.width))
    if rtl:
        set_rtl_paragraph(paragraph)
        # Keep the physical start of the frame in place after mirroring.
        fmt.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    props = paragraph._p.get_or_add_pPr()
    frame = _property(props, "w:framePr", "w:widowControl", "w:autoSpaceDE", "w:spacing")
    for name, value in (("x", box.x0), ("y", top), ("w", box.width), ("h", box.height + extra)):
        frame.set(qn(f"w:{name}"), str(round(20 * value)))
    frame.set(qn("w:vAnchor"), "page")
    frame.set(qn("w:hAnchor"), "page")
    frame.set(qn("w:wrap"), "none")
    frame.set(qn("w:hRule"), "exact")
    _property(props, "w:textDirection").set(qn("w:val"), "btLr" if upward else "tbRl")
    line.make_docx(paragraph, rtl_paragraph=rtl)


def add_drop_cap(paragraph, lines, gap, size):
    """Create the separate framed paragraph Word uses for a dropped initial."""
    cap = paragraph.insert_paragraph_before()
    reset_paragraph_format(cap, line_spacing=Pt(size))
    props = cap._p.get_or_add_pPr()
    frame = _property(props, "w:framePr", "w:widowControl", "w:autoSpaceDE", "w:spacing")
    frame.set(qn("w:dropCap"), "drop")
    frame.set(qn("w:lines"), str(lines))
    frame.set(qn("w:wrap"), "around")
    frame.set(qn("w:hSpace"), str(max(0, round(20 * gap))))
    frame.set(qn("w:vAnchor"), "text")
    frame.set(qn("w:hAnchor"), "text")
    return cap


def add_separator(doc, stroke, column, gap, following_top):
    """Use an editable paragraph border within the existing inter-paragraph gap."""
    rect = stroke.bbox
    below = following_top - rect.y1
    above = gap - below - stroke.width
    paragraph = doc.add_paragraph()
    fmt = reset_paragraph_format(paragraph, line_spacing=Pt(below))
    fmt.space_before = Pt(above)
    fmt.left_indent = Pt(max(0, rect.x0 - column.x0))
    fmt.right_indent = Pt(max(0, column.x1 - rect.x1))
    fmt.keep_with_next = True
    props = paragraph._p.get_or_add_pPr()
    borders = _property(props, "w:pBdr", "w:autoSpaceDE", "w:spacing")
    line = OxmlElement("w:top")
    borders.append(line)
    line.set(qn("w:val"), "single")
    line.set(qn("w:sz"), str(min(96, max(2, round(stroke.width * 8)))))
    line.set(qn("w:space"), "0")
    line.set(qn("w:color"), f"{stroke.color:06X}")


def set_hidden_property(p):
    '''Hide paragraph. This method just sets the paragraph property, while the added text must
    be hided explicitly.

        r = p.add_run()
        r.text = "Hidden"
        r.font.hidden = True

    Args:
        p (Paragraph): python-docx created paragraph.
    '''
    paragraph_mark = _property(p._p.get_or_add_pPr(), "w:rPr", "w:sectPr", "w:pPrChange")
    _property(paragraph_mark, "w:vanish").set(qn("w:val"), "1")


# ---------------------------------------------------------
# text properties
# ---------------------------------------------------------
def set_complex_script(run, *, rtl):
    """Match complex-script typography to the source run, including half-points."""
    props = run._r.get_or_add_rPr()
    props.rFonts.set(qn("w:cs"), run.font.name)
    run.font.cs_bold = run.bold
    run.font.cs_italic = run.italic
    size = _property(props, "w:szCs", "w:highlight", "w:u", "w:shd", "w:vertAlign", "w:rtl")
    size.set(qn("w:val"), props.sz.get(qn("w:val")))
    # Do not force strongly left-to-right characters into a right-to-left run.
    if rtl:
        run.font.rtl = True


def set_char_scaling(p_run, scale:float=1.0):
    '''Set character spacing: scaling. 
    
    Manual operation in MS Word: Font | Advanced | Character Spacing | Scaling.
    
    Args:
        p_run (docx.text.run.Run): Proxy object wrapping <w:r> element.
        scale (float, optional): scaling factor. Defaults to 1.0.
    '''
    value = max(1, min(600, round(100 * scale)))
    _property(p_run._r.get_or_add_rPr(), "w:w", "w:sz").set(qn("w:val"), str(value))


def raise_text(run, points):
    """Move the baseline in half-points without changing the glyph size."""
    position = _property(run._r.get_or_add_rPr(), "w:position", "w:sz", "w:szCs")
    position.set(qn("w:val"), str(max(0, min(31680, round(2 * points)))))


def set_char_spacing(p_run, space:float=0.0):
    '''Set character spacing. 
    
    Manual operation in MS Word: Font | Advanced | Character Spacing | Spacing.
    
    Args:
        p_run (docx.text.run.Run): Proxy object wrapping <w:r> element.
        space (float, optional): Spacing value in Pt. Expand if positive else condense. Defaults to 0.0.
    '''
    spacing = _property(p_run._r.get_or_add_rPr(), "w:spacing", "w:w", "w:sz")
    spacing.set(qn("w:val"), str(round(20 * space)))


def set_char_shading(p_run, srgb:int):
    '''Set character shading color, in case the color is out of highlight color scope.
    
    Reference: 
        http://officeopenxml.com/WPtextShading.php
    
    Args:
        p_run (docx.text.run.Run): Proxy object wrapping <w:r> element.
        srgb (int): Color value.
    '''
    # try to set highlight first using python-docx built-in method
    # Here give 6/16 of the valid highlight colors
    color_map = {        
        rgb_value((1,0,0)): WD_COLOR_INDEX.RED,
        rgb_value((0,1,0)): WD_COLOR_INDEX.BRIGHT_GREEN,
        rgb_value((0,0,1)): WD_COLOR_INDEX.BLUE,
        rgb_value((1,1,0)): WD_COLOR_INDEX.YELLOW,
        rgb_value((1,0,1)): WD_COLOR_INDEX.PINK,
        rgb_value((0,1,1)): WD_COLOR_INDEX.TURQUOISE
    }
    srgb = rgb24(srgb)
    if srgb in color_map:
        p_run.font.highlight_color = color_map[srgb]

    # set char shading
    else:
        c = f"{srgb:06x}"
        xml = r'<w:shd {} w:val="clear" w:color="auto" w:fill="{}"/>'.format(nsdecls('w'), c)
        p_run._r.get_or_add_rPr().insert(0, parse_xml(xml))


def set_char_underline(p_run, srgb:int):
    '''Set underline and color.
    
    Args:
        p_run (docx.text.run.Run): Proxy object wrapping <w:r> element.
        srgb (int): Color value.
    '''
    c = f"{rgb24(srgb):06x}"
    xml = r'<w:u {} w:val="single" w:color="{}"/>'.format(nsdecls('w'), c)
    p_run._r.get_or_add_rPr().insert(0, parse_xml(xml))


def current_section(document):
    """Use the body-level section without enumerating prior sections."""
    return Section(document.element.body.get_or_add_sectPr(), document.part)


def add_section(document, start, *, gap=None):
    """Format the new break and its preceding paragraph with local XML lookups."""
    section = document.add_section(start)
    separator = section._sectPr.getprevious()
    reset_paragraph_format(Paragraph(separator, document), Pt(MIN_LINE_SPACING))
    if gap is not None:
        previous = next(separator.itersiblings(qn("w:p"), preceding=True), None)
        if previous is not None:
            Paragraph(previous, document).paragraph_format.space_after = Pt(gap)
    return section


def first_paragraph_after(document, previous):
    """Find a page's first body paragraph, skipping nested paragraphs in tables."""
    if previous is None:
        node = document.element.body.find(qn("w:p"))
    else:
        node = next(previous.itersiblings(qn("w:p")), None)
    return Paragraph(node, document) if node is not None else document.add_paragraph()


def record_page_start(document, page_id):
    """Remember the boundary after the section break, before adding any content."""
    part = document.part
    if not hasattr(part, "_pdf2docx_page_starts"):
        part._pdf2docx_page_starts = {}
    part._pdf2docx_page_starts[page_id] = document.element.body.sectPr.getprevious()


def add_page_link(paragraph, page, text):
    """Keep the text as an ordinary run until the destination has been rendered."""
    run = paragraph.add_run(text)
    if type(page) is int and page >= 0:
        part = paragraph.part
        if not hasattr(part, "_pdf2docx_page_links"):
            part._pdf2docx_page_links = {}
        part._pdf2docx_page_links.setdefault(page, []).append(run._r)
    return run


def resolve_page_links(document, *, page_bookmarks=False):
    """Mark surviving PDF pages, by default only those referenced by a link."""
    starts = getattr(document.part, "_pdf2docx_page_starts", {})
    links = getattr(document.part, "_pdf2docx_page_links", {})
    targets = starts if page_bookmarks else links
    for page in targets:
        if page not in starts:
            continue
        previous = starts[page]
        first = previous.getnext() if previous is not None else document.element.body[0]
        paragraph = next(first.iter(qn("w:p")), None)
        if paragraph is None:
            # A blank final page has no paragraph after its section break.
            paragraph = document.add_paragraph()._p
        name = f"PdfPage{page + 1}"
        start = OxmlElement("w:bookmarkStart")
        start.set(qn("w:name"), name)
        start.set(qn("w:id"), str(page))
        end = OxmlElement("w:bookmarkEnd")
        end.set(qn("w:id"), str(page))
        offset = 1 if paragraph.pPr is not None else 0
        paragraph.insert(offset, start)
        paragraph.insert(offset + 1, end)
        for run in links.get(page, ()):
            link = OxmlElement("w:hyperlink")
            link.set(qn("w:anchor"), name)
            link.set(qn("w:history"), "1")
            run.getparent().replace(run, link)
            link.append(run)


def add_hyperlink(paragraph, url, text):
    """Create a paragraph-level hyperlink and return its run for formatting."""
    relationship = paragraph.part.relate_to(url, RELATIONSHIP_TYPE.HYPERLINK, is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), relationship)
    link.set(qn("w:history"), "1")
    # Move the existing run inside the link. A link nested inside a run is
    # invalid WordprocessingML and is invisible to document readers.
    run = paragraph.add_run(text)
    link.append(run._r)
    paragraph._p.append(link)
    return run


def _orient_picture(drawing, rotation, flip_v):
    """DrawingML applies a local vertical reflection before its clockwise rotation."""
    if rotation % 360 or flip_v:
        transform = drawing.xpath('.//pic:spPr/a:xfrm')[0]
        if rotation % 360:
            transform.set('rot', str(int((rotation % 360) * 60000)))
        if flip_v:
            transform.set('flipV', '1')


def add_image(p, image_path_or_stream, x_pos, y_pos, width, height, rotation=0, flip_v=False, *, description=''):
    """Keep images within table cells inline so their positions remain cell-relative."""
    in_cell = isinstance(p._parent, _Cell)
    if (rotation % 360 or flip_v) and not in_cell:
        add_float_image(p, image_path_or_stream, width, pos_x=x_pos, pos_y=y_pos,
                        height=height, rotation=rotation, flip_v=flip_v, description=description)
    else:
        picture = p.add_run().add_picture(image_path_or_stream, width=Pt(width), height=Pt(height))
        _orient_picture(picture._inline, rotation, flip_v)
        if description:
            picture._inline.docPr.set('descr', description)
    p.paragraph_format.line_spacing = 1.0


class _CT_Anchor(BaseOxmlElement):
    """
    ``<w:anchor>`` element, container for a floating image.
    """
    extent = OneAndOnlyOne('wp:extent')
    docPr = OneAndOnlyOne('wp:docPr')
    graphic = OneAndOnlyOne('a:graphic')

    @classmethod
    def new(cls, cx, cy, shape_id, pic, pos_x, pos_y):
        """
        Return a new ``<wp:anchor>`` element populated with the values passed
        as parameters.
        """
        anchor = parse_xml(cls._anchor_xml(pos_x, pos_y))
        anchor.extent.cx = cx
        anchor.extent.cy = cy
        anchor.docPr.id = shape_id
        anchor.docPr.name = 'Picture %d' % shape_id
        anchor.graphic.graphicData.uri = (
            'http://schemas.openxmlformats.org/drawingml/2006/picture'
        )
        anchor.graphic.graphicData._insert_pic(pic)
        return anchor

    @classmethod
    def new_pic_anchor(cls, shape_id, rId, filename, cx, cy, pos_x, pos_y):
        """
        Return a new `wp:anchor` element containing the `pic:pic` element
        specified by the argument values.
        """
        pic_id = 0  # Word doesn't seem to use this, but does not omit it
        pic = CT_Picture.new(pic_id, filename, rId, cx, cy)
        return cls.new(cx, cy, shape_id, pic, pos_x, pos_y)

    @classmethod
    def _anchor_xml(cls, pos_x, pos_y):
        return (
            '<wp:anchor distT="0" distB="0" distL="0" distR="0" simplePos="0" relativeHeight="0" \n'
            '           behindDoc="1" locked="0" layoutInCell="1" allowOverlap="1" \n'
            '           %s>\n'
            '  <wp:simplePos x="0" y="0"/>\n'
            '  <wp:positionH relativeFrom="page">\n'
            '    <wp:posOffset>%d</wp:posOffset>\n'
            '  </wp:positionH>\n'
            '  <wp:positionV relativeFrom="page">\n'
            '    <wp:posOffset>%d</wp:posOffset>\n'
            '  </wp:positionV>\n'                    
            '  <wp:extent cx="914400" cy="914400"/>\n'
            '  <wp:wrapNone/>\n'
            '  <wp:docPr id="666" name="unnamed"/>\n'
            '  <wp:cNvGraphicFramePr>\n'
            '    <a:graphicFrameLocks noChangeAspect="1"/>\n'
            '  </wp:cNvGraphicFramePr>\n'
            '  <a:graphic>\n'
            '    <a:graphicData uri="URI not set"/>\n'
            '  </a:graphic>\n'
            '</wp:anchor>' % ( nsdecls('wp', 'a', 'pic', 'r'), int(pos_x), int(pos_y) )
        )

register_element_cls('wp:anchor', _CT_Anchor)


def _scan_layer(part, descriptor, shape_id):
    """Each layer is independently replaceable, even when pixels are repeated."""
    image = DocxImage.from_file(descriptor)
    name = f"scan{shape_id}.{image.ext}"
    spool = getattr(part, "_pdf2docx_spool_layer", None)
    if spool is not None:
        image_part = spool(name, image)
    else:
        image_part = ImagePart.from_image(image, PackURI(f"/word/media/{name}"))
    return part.relate_to(image_part, RELATIONSHIP_TYPE.IMAGE), image


def _describe_layer(anchor, mrc):
    """Attach machine-readable bounds without placing JSON in the alt text."""
    anchor.set("relativeHeight", str(mrc["order"]))
    anchor.docPr.set("descr", f"Scanned page {mrc['group']}, layer {mrc['order'] + 1} of {mrc['layers']}")
    extensions = OxmlElement("a:extLst")
    extension = OxmlElement("a:ext")
    uri = "https://pdf2docx.transmute.sh/ns/mrc/v1"
    extension.set("uri", uri)
    payload = extension.makeelement(f"{{{uri}}}layer")
    payload.text = json.dumps(mrc, separators=(",", ":"))
    extension.append(payload)
    extensions.append(extension)
    anchor.docPr.append(extensions)


def add_float_image(p, image_path_or_stream, width, pos_x=0, pos_y=0, *,
                    mrc=None, height=None, rotation=0, flip_v=False, description=""):
    """Position a picture in points, retaining its encoded pixels at quarter turns."""
    run = p.add_run()
    shape_id = run.part.next_id
    if mrc is not None:
        rId, image = _scan_layer(run.part, image_path_or_stream, shape_id)
    else:
        rId, image = run.part.get_or_add_image(image_path_or_stream)
    cx, cy = image.scaled_dimensions(Pt(width), Pt(height) if height is not None else None)
    x, y = Pt(pos_x), Pt(pos_y)
    if rotation % 180:
        # DrawingML rotates about the center of the unrotated picture.
        x += (cx - cy) // 2
        y += (cy - cx) // 2
        cx, cy = cy, cx
    anchor = _CT_Anchor.new_pic_anchor(shape_id, rId, image.filename, cx, cy, x, y)
    if mrc is not None:
        _describe_layer(anchor, mrc)
    if description:
        anchor.docPr.set("descr", description)
    _orient_picture(anchor, rotation, flip_v)
    run._r.add_drawing(anchor)


# ---------------------------------------------------------
# table properties
# ---------------------------------------------------------
def indent_table(table, indent:float):
    '''Indent a table.
    
    Args:
        table (Table): ``python-docx`` Table object.
        indent (float): Indent value, the basic unit is 1/20 pt.
    '''
    node = _property(table._tbl.tblPr, "w:tblInd", "w:tblBorders", "w:shd", "w:tblLayout",
                     "w:tblCellMar", "w:tblLook", "w:tblCaption", "w:tblDescription")
    node.set(qn("w:w"), str(round(20 * indent)))
    node.set(qn("w:type"), "dxa")
    # Word's compatibility layout and LibreOffice can position a table
    # relative to the first cell's text using a default 108-twip inset.
    # Individual cell overrides alone do not move the table border.
    margins = _property(table._tbl.tblPr, "w:tblCellMar", "w:tblLook",
                        "w:tblCaption", "w:tblDescription")
    for edge in ("start", "end"):
        node = _cell_edge(margins, edge)
        node.set(qn("w:w"), "0")
        node.set(qn("w:type"), "dxa")


def set_column_widths(table, widths: list[float]) -> None:
    """Match the fixed Word table grid and vertical continuations to the PDF."""
    for column, width in zip(table.columns, widths):
        column.width = Pt(width)

    # python-docx exposes the restart cell for every row of a vertical merge.
    # Its continuation elements need explicit widths in the underlying XML.
    for row in table._tbl.tr_lst:
        start = 0
        for cell in row.tc_lst:
            end = start + cell.grid_span
            if cell.vMerge == "continue":
                cell.width = Pt(sum(widths[start:end]))
            start = end


_CELL_EDGES = ("top", "start", "bottom", "end", "insideH", "insideV")


def _cell_edge(parent, edge):
    """Reuse an edge and keep partial style updates in WordprocessingML order."""
    tag = qn("w:" + edge)
    node = parent.find(tag)
    if node is None:
        node = OxmlElement("w:" + edge)
        for following in _CELL_EDGES[_CELL_EDGES.index(edge) + 1:]:
            sibling = parent.find(qn("w:" + following))
            if sibling is not None:
                sibling.addprevious(node)
                break
        else:
            parent.append(node)
    return node


def set_cell_margins(cell:_Cell, **kwargs):
    '''Set cell margins. Provided values are in twentieths of a point (1/1440 of an inch).
    
    Reference: 

        * https://blog.csdn.net/weixin_44312186/article/details/104944773
        * http://officeopenxml.com/WPtableCellMargins.php
    
    Args:
        cell (_Cell): ``python-docx`` Cell instance you want to modify.
        kwargs (dict): Dict with keys: top, bottom, start, end.
        
    Usage::
    
        set_cell_margins(cell, top=50, start=50, bottom=50, end=50)    
    '''
    margins = _property(cell._tc.get_or_add_tcPr(), "w:tcMar", "w:textDirection",
                        "w:tcFitText", "w:vAlign", "w:hideMark")
    for edge in _CELL_EDGES[:4]:
        if edge in kwargs:
            node = _cell_edge(margins, edge)
            node.set(qn("w:w"), str(round(kwargs[edge])))
            node.set(qn("w:type"), "dxa")


def set_cell_shading(cell:_Cell, srgb:int):
    '''Set cell background-color.

    Reference:
        https://stackoverflow.com/questions/26752856/python-docx-set-table-cell-background-and-text-color
    
    Args:
        cell (_Cell): ``python-docx`` Cell instance you want to modify
        srgb (int): RGB color value.
    '''
    shading = _property(cell._tc.get_or_add_tcPr(), "w:shd", "w:noWrap", "w:tcMar",
                        "w:textDirection", "w:tcFitText", "w:vAlign", "w:hideMark")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:fill"), f"{rgb24(srgb):06X}")


def set_cell_border(cell:_Cell, **kwargs):
    '''Set cell`s border.
    
    Reference:
        * https://stackoverflow.com/questions/33069697/how-to-setup-cell-borders-with-python-docx
        * https://blog.csdn.net/weixin_44312186/article/details/104944110

    Args:
        cell (_Cell): ``python-docx`` Cell instance you want to modify.
        kwargs (dict): Dict with keys: top, bottom, start, end.

    Usage::
    
        set_cell_border(
            cell,
            top={"sz": 12, "val": "single", "color": "#FF0000", "space": "0"},
            bottom={"sz": 12, "color": "#00FF00", "val": "single"},
            start={"sz": 24, "val": "dashed", "shadow": "true"},
            end={"sz": 12, "val": "dashed"},
        )
    '''
    if not kwargs:
        return
    borders = _property(cell._tc.get_or_add_tcPr(), "w:tcBorders", "w:shd", "w:noWrap",
                        "w:tcMar", "w:textDirection", "w:tcFitText", "w:vAlign", "w:hideMark")
    for edge in _CELL_EDGES:
        data = kwargs.get(edge)
        if not data:
            continue
        element = _cell_edge(borders, edge)
        for key in ("sz", "val", "color", "space", "shadow"):
            if key not in data:
                continue
            value = data[key]
            if key == "sz":
                # Word accepts border widths in eighths of a point.
                value = max(2, min(96, round(float(value))))
            elif key == "color":
                value = value.removeprefix("#")
            element.set(qn("w:" + key), str(value))


def set_vertical_cell_direction(cell:_Cell, direction:str='btLr'):
    '''Set vertical text direction for cell.

    Reference:
        https://stackoverflow.com/questions/47738013/how-to-rotate-text-in-table-cells
    
    Args:
        direction (str): Either "tbRl" (top to bottom) or "btLr" (bottom to top).
    '''
    node = _property(cell._tc.get_or_add_tcPr(), "w:textDirection", "w:tcFitText",
                     "w:vAlign", "w:hideMark")
    node.set(qn("w:val"), direction)
