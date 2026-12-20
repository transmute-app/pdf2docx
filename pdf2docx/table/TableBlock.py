# -*- coding: utf-8 -*-

'''Table block object parsed from raw image and text blocks.

Data Structure::

    {
        'type': int
        'bbox': (x0, y0, x1, y1),
        'rows': [
            {
                "bbox": (x0, y0, x1, y1),
                "height": float,
                "cells": [
                    {
                        'bbox': (x0, y0, x1, y1),
                        'border_color': (sRGB,,,), # top, right, bottom, left
                        'bg_color': sRGB,
                        'border_width': (,,,),
                        'merged_cells': (x,y), # this is the bottom-right cell of merged region: x rows, y cols
                        'blocks': [ {text blocks} ]
                    }, # end of cell
                    {},
                    None, # merged cell
                    ...
                ]
            }, # end of row
            {...} # more rows
        ] # end of row
    }
'''


from bisect import bisect_left, bisect_right
from itertools import accumulate

from .Row import Row
from .Rows import Rows
from ..common.Block import Block
from ..common.share import BlockType, rect_coords
from ..common import docx


class _CellContents:
    """Narrow candidates by position before the existing per-cell layout checks."""

    def __init__(self, items):
        self.items = list(items)
        self.entries = sorted(enumerate(self.items), key=lambda entry: entry[1].bbox.y0)
        self.tops = [item.bbox.y0 for _, item in self.entries]
        # A line or picture starting far above the cell can span several rows.
        # Only discard a prefix when every bottom edge is above the query.
        self.bottoms = list(accumulate((item.bbox.y1 for _, item in self.entries), max))

    def overlapping(self, box):
        start = bisect_right(self.bottoms, box.y0)
        end = bisect_left(self.tops, box.y1)
        indexes = [
            i for i, item in self.entries[start:end]
            if item.bbox.y1 > box.y0 and item.bbox.x0 < box.x1 and item.bbox.x1 > box.x0
        ]
        # Clipping and paragraph assembly depend on the original input order.
        return [self.items[i] for i in sorted(indexes)]


class TableBlock(Block):
    '''Table block.'''
    def __init__(self, raw: dict | None = None):
        if raw is None: raw = {}
        super().__init__(raw)

        # collect rows
        self._rows = Rows(parent=self).restore(raw.get('rows', []))

        # New tables default to lattice. Restored stream tables must still
        # honor the opt-in filter during extraction, including in nested cells.
        if raw.get("type") == BlockType.STREAM_TABLE.value:
            self.set_stream_table_block()
        else:
            self.set_lattice_table_block()

    def __getitem__(self, idx):
        try:
            row = self._rows[idx]
        except IndexError:
            msg = f'Row index {idx} out of range'
            raise IndexError(msg)
        else:
            return row

    def __iter__(self):
        return (row for row in self._rows)

    def __len__(self):
        return len(self._rows)

    @property
    def num_rows(self):
        '''Count of rows.'''
        return len(self._rows)

    @property
    def num_cols(self):
        '''Count of columns.'''
        return len(self._rows[0]) if self.num_rows else 0

    @property
    def text(self):
        '''Get text contained in each cell.

        Returns:
            list: 2D-list with each element representing text in cell.
        '''
        return [ [cell.text for cell in row] for row in self._rows ]

    @property
    def outer_bbox(self):
        '''Outer bbox with border considered.'''
        x0, y0, x1, y1 = rect_coords(self.bbox)
        w0_top, w0_right, w0_bottom, w0_left = self[0][0].border_width
        w1_top, w1_right, w1_bottom, w1_left = self[-1][-1].border_width
        return (x0-w0_left/2.0, y0-w0_top/2.0, x1+w1_right/2.0, y1+w1_bottom/2.0)


    def append(self, row:Row):
        '''Append row to table and update bbox accordingly.

        Args:
            row (Row): Target row to add.
        '''
        self._rows.append(row)


    def store(self):
        res = super().store()
        res.update({
            'rows': self._rows.store()
        })
        return res


    def assign_blocks(self, blocks:list):
        '''Assign ``blocks`` to associated cell.

        Args:
            blocks (list): A list of text/table blocks.
        '''
        contents = _CellContents(blocks)
        for row in self._rows:
            for cell in row:
                if cell:
                    cell.assign_blocks(contents.overlapping(cell.bbox))


    def assign_shapes(self, shapes:list):
        '''Assign ``shapes`` to associated cell.

        Args:
            shapes (list): A list of Shape.
        '''
        contents = _CellContents(shapes)
        for row in self._rows:
            for cell in row:
                if cell:
                    cell.assign_shapes(contents.overlapping(cell.working_bbox))


    def parse(self, **settings):
        '''Parse layout under cell level.

        Args:
            settings (dict): Layout parsing parameters.
        '''
        for row in self._rows:
            for cell in row:
                if not cell: continue
                cell.parse(**settings)


    def plot(self, page):
        '''Plot table block, i.e. cell/line/span, for debug purpose.
        
        Args:
            page (fitz.Page): pdf page.
            content (bool): Plot text blocks contained in cells if True.
            style (bool): Plot cell style if True, e.g. border width, shading.
            color (bool): Plot border stroke color if ``style=False``.
        '''
        for row in self._rows:
            for cell in row:                
                if not cell: continue  # ignore merged cells   
                cell.plot(page)


    def make_docx(self, table):
        '''Create docx table.
        
        Args:
            table (Table): ``python-docx`` table instance.
        '''
        # set left indent
        docx.indent_table(table, self.left_space)

        # Table.cell() rebuilds python-docx's entire logical grid on every
        # lookup. Cache it once and track the merges as we write each row.
        cells = table._cells
        cols = self.num_cols
        grid = [cells[i:i + cols] for i in range(0, len(cells), cols)] if cols else []
        for i, row in enumerate(table.rows):
            self._rows[i].make_docx(row, grid, i)

        widths = self._column_widths()
        if widths:
            docx.set_column_widths(table, widths)

    def _column_widths(self) -> list[float] | None:
        """Recover grid boundaries from visible cells, including spanning cells."""
        borders: dict[int, float] = {}
        for row in self:
            for start, cell in enumerate(row):
                if not cell:
                    continue
                end = start + cell.merged_cells[1]
                borders.setdefault(start, cell.bbox.x0)
                borders.setdefault(end, cell.bbox.x1)

        # A border hidden by a merge in every row cannot be inferred reliably.
        if any(i not in borders for i in range(self.num_cols + 1)):
            return None
        widths = [borders[i + 1] - borders[i] for i in range(self.num_cols)]
        return widths if all(w > 0 for w in widths) else None
