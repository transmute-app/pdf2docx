'''Table Cell object.'''

from collections.abc import Sequence

import pymupdf as fitz
from docx.shared import Pt
from ..common.Element import Element
from ..common.share import TextDirection, rect_coords, rgb24
from ..layout.Layout import Layout
from ..common import docx


class Cell(Layout):
    '''Cell object.'''
    def __init__(self, raw: dict | None = None):
        raw = raw or {}
        super().__init__()
        self.restore(raw) # restore blocks and shapes

        # more cell properties
        self.bg_color: int | None = raw.get('bg_color')
        self.border_color: Sequence[int] = raw.get('border_color', (0, 0, 0, 0))
        self.border_width: Sequence[float] = raw.get('border_width', (0, 0, 0, 0))
        self.merged_cells: Sequence[int] = raw.get('merged_cells', (1, 1))

    def _block_text(self, block):
        '''Get text from a block, always returning a str (for join).'''
        # Reading a table's text walks its descendants. Avoid evaluating
        # the property twice at each nesting level through hasattr().
        t = getattr(block, "text", "<NEST TABLE>")
        if t is None:
            return ''
        if isinstance(t, list):
            return '\n'.join(str(x) for x in t)
        return str(t)

    @property
    def text(self):
        '''Text contained in this cell.'''
        if not self: return None
        return "\n".join(self._block_text(block) for block in self.blocks)


    @property
    def working_bbox(self):
        '''Inner bbox with border excluded.'''
        x0, y0, x1, y1 = rect_coords(self.bbox)
        w_top, w_right, w_bottom, w_left = self.border_width
        bbox = (x0+w_left/2.0, y0+w_top/2.0, x1-w_right/2.0, y1-w_bottom/2.0)
        return Element().update_bbox(bbox).bbox # convert to fitz.Rect


    def fit_label(self, block, width):
        """Keep the last word or digit visible when a fallback font is wider.

        In a fixed-height row Word can wrap a label onto an invisible
        second line. Reclaim a little indentation for a single label before
        adjusting text width. Leave body paragraphs and tab stops alone.
        """
        if (not block.is_text_block or len(block.lines) != 1 or not block.is_horizontal_text
                or block.right_to_left or block.first_line_space):
            return
        line = block.lines[0]
        spans = line.spans
        if (not spans or line.image_spans or line.tab_leader
                or not 4 <= len(line.raw_text.rstrip()) <= 40):
            return
        # A superscript reference still takes horizontal space. Fit the label
        # and its marker together while keeping their independent styles.
        if len(spans) > 1 and not any(span.flags & 1 for span in spans):
            return
        if (all(span.flags & 1 for span in spans)
                or any(span.char_spacing or span.text_scale > 1 for span in spans)):
            return
        estimated = 0.0
        for i, span in enumerate(spans):
            label = span.text.replace("’", "'").replace("−", "-").replace("–", "-")
            if i == len(spans) - 1:
                label = label.rstrip()
            if not label.isascii() or not label.isprintable():
                return
            estimated += self._label_width(span, label)
        if estimated <= 0 or estimated < block.bbox.width + 0.5:
            return
        available = width - block.left_space - block.right_space
        if estimated <= available:
            return
        # Word rounds character scaling to whole percentages. Reserve one
        # step for long labels where rounding can exceed half a point.
        reserve = max(0.5, 0.01 * estimated)
        space = max(0, width - estimated - reserve)
        block.left_space = min(block.left_space, space)
        block.right_space = min(block.right_space, space)
        if width - reserve < estimated:
            factor = (width - reserve) / estimated
            for span in spans:
                span.text_scale = min(span.text_scale, max(0.75, span.text_scale * factor))


    @staticmethod
    def _label_width(span, label):
        # Use a common substitute for short Latin labels in condensed fonts.
        # Some embedded sans faces also set the serif flag. Use the known
        # metric-compatible families for Times and Courier instead.
        family = span.font.replace(" ", "").casefold()
        if family.startswith(("times", "nimbusrom", "liberationserif")):
            face = "tibo" if span.flags & 16 else "tiro"
        elif family.startswith(("courier", "nimbusmon", "liberationmono")):
            face = "cour"
        else:
            face = "hebo" if span.flags & 16 else "helv"
        return fitz.get_text_length(label, fontname=face, fontsize=span.size) * span.text_scale


    def store(self):
        if not bool(self): return None
        res = super().store()
        res.update({
            'bg_color': self.bg_color,
            'border_color': self.border_color,
            'border_width': self.border_width,
            'merged_cells': self.merged_cells
        })
        return res


    def plot(self, page, stroke: tuple = (0, 0, 0), width: float = 0.5,
             fill: tuple | None = None, dashes: str | None = None):
        '''Plot cell and its sub-layout.'''
        super().plot(page, stroke, width, fill, dashes)
        self.blocks.plot(page)


    def make_docx(self, grid, indexes):
        """Style a Word cell and keep its logical references current after merging."""
        i, j = indexes
        docx_cell = grid[i][j]
        self._set_style(grid, indexes)
        if not self:
            return

        n_row, n_col = self.merged_cells
        end_row, end_col = i + n_row, j + n_col
        if (n_row, n_col) != (1, 1) and end_row <= len(grid) and end_col <= len(grid[i]):
            docx_cell = docx_cell.merge(grid[end_row-1][end_col-1])
            for row in range(i, end_row):
                for col in range(j, end_col):
                    grid[row][col] = docx_cell

        # ---------------------
        # cell width (cell height is set by row height)
        # ---------------------
        # experience: width of merged cells may change if not setting width for merged cells
        docx_cell.width = Pt(self.bbox.width)

        # insert contents
        # NOTE: there exists an empty paragraph already in each cell, which should be deleted
        # first to avoid unexpected layout. `docx_cell._element.clear_content()` works here.
        # But, docx requires at least one paragraph in each cell, otherwise resulting in a
        # repair error.
        if self.blocks:
            docx_cell._element.clear_content()
            self.blocks.make_docx(docx_cell)


    def _set_style(self, grid, indexes):
        """Set the PDF cell's borders, background and writing direction."""
        i, j = indexes
        docx_cell = grid[i][j]
        n_row, n_col = self.merged_cells

        # ---------------------
        # border style
        # ---------------------
        # NOTE: border width is specified in eighths of a point, with a minimum value of
        # two (1/4 of a point) and a maximum value of 96 (twelve points)
        keys = ('top', 'end', 'bottom', 'start')
        kwargs = {}
        for k, w, c in zip(keys, self.border_width, self.border_color):
            # skip if width=0 -> will not show in docx
            if not w: continue

            kwargs[k] = {
                'sz': 8*w, 'val': 'single', 'color': f"{rgb24(c):06X}"
            }

        # merged cells are assumed to have same borders with the main cell
        for row in grid[i:i+n_row]:
            for cell in row[j:j+n_col]:
                docx.set_cell_border(cell, **kwargs)

        # ---------------------
        # cell bg-color
        # ---------------------
        if self.bg_color is not None:
            docx.set_cell_shading(docx_cell, self.bg_color)

        # ---------------------
        # clear cell margin
        # ---------------------
        # NOTE: the start position of a table is based on text in cell, rather than
        # left border of table. They're almost aligned if left-margin of cell is zero.
        docx.set_cell_margins(docx_cell, start=0, end=0)

        # set vertical direction if contained text blocks are in vertical direction
        if self.blocks.is_vertical_text:
            direction = "tbRl" if self.blocks.text_direction == TextDirection.TOP_BOTTOM else "btLr"
            docx.set_vertical_cell_direction(docx_cell, direction)
