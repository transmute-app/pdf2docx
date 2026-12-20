'''
A group of text elements, distinguished to ``Shape`` elements. For instance, ``TextBlock``, 
``ImageBlock`` or ``TableBlock`` after parsing, while ``Line`` instances at the beginning, 
and a combination of ``Line`` and ``TableBlock`` during parsing process.
'''

import logging
from bisect import bisect_left, bisect_right
from collections.abc import Iterable
from itertools import pairwise
from statistics import multimode
from docx.shared import Pt
from ..common import constants
from ..common.Collection import ElementCollection
from ..common.share import (BlockType, lower_round, rgb_value, is_list_item)
from ..common.Block import Block
from ..common.Element import Element
from ..common.docx import (reset_paragraph_format, delete_paragraph, add_separator)
from ..text.DropCaps import find_drop_caps, split_initial
from ..text.TextBlock import TextBlock
from ..text.TextSpan import TextSpan
from ..text.Line import Line, bullet_row
from ..text.Lines import Lines
from ..table.Cell import Cell
from ..table.statement import join_statements, starts_statement, statement_label
from ..image.ImageBlock import ImageBlock
from ..shape.Shape import Fill, Stroke
from ..table.TableBlock import TableBlock

logger = logging.getLogger(__name__)


class Blocks(ElementCollection):
    '''Block collections.'''
    def __init__(self, instances: Iterable[Block | Line] | None = None, parent=None):
        ''' A collection of text based elements, e.g. lines, images or blocks.'''
        super().__init__(instances, parent)
        self._floating_image_blocks: list[ImageBlock] = []


    def _update_bbox(self, block: Element):
        '''Override. The parent is ``Layout``, which is not necessary to update its bbox. 
        So, do nothing but required here.
        '''
        pass


    @property
    def floating_image_blocks(self):
        return self._floating_image_blocks


    @property
    def lattice_table_blocks(self):
        '''Get lattice table blocks contained in this Collection.'''
        return list(filter(
            lambda block: isinstance(block, Block) and block.is_lattice_table_block, self._instances))


    @property
    def stream_table_blocks(self):
        '''Get stream table blocks contained in this Collection.'''
        return list(filter(
            lambda block: isinstance(block, Block) and block.is_stream_table_block, self._instances))


    @property
    def table_blocks(self):
        '''Get table blocks contained in this Collection.'''
        return list(filter(
            lambda block: isinstance(block, Block) and block.is_table_block, self._instances))


    @property
    def inline_image_blocks(self):
        '''Get inline image blocks contained in this Collection.'''
        return list(filter(
            lambda block: isinstance(block, Block) and block.is_inline_image_block, self._instances))


    @property
    def text_blocks(self):
        '''Get text/image blocks contained in this Collection.'''
        return list(filter(
            lambda block: isinstance(block, Block) and block.is_text_image_block, self._instances))


    def restore(self, raws:list):
        '''Clean current instances and restore them from source dict.
        ImageBlock is converted to ImageSpan contained in TextBlock.

        Args:
            raws (list): A list of raw dicts representing text/image/table blocks.

        Returns:
            Blocks: self
        '''
        self.reset()  # clean current instances
        self._floating_image_blocks.clear()
        for raw_block in raws:
            block_type = raw_block.get('type', -1) # type: int
            
            if block_type == BlockType.FLOAT_IMAGE.value:
                image = ImageBlock(raw_block)
                image.set_float_image_block()
                self._floating_image_blocks.append(image)
                continue

            # inline image block -> text block
            if block_type == BlockType.IMAGE.value:
                block = ImageBlock(raw_block).to_text_block()
            
            # text block
            elif block_type == BlockType.TEXT.value:
                block = TextBlock(raw_block)
            
            # table block
            elif block_type in (BlockType.LATTICE_TABLE.value, BlockType.STREAM_TABLE.value):
                block = TableBlock(raw_block)
            
            else:
                block = None            
            
            # add to list
            self.append(block)
        
        return self


    def clean_up(self, float_image_ignorable_gap:float, line_overlap_threshold:float):
        '''Clean up blocks in page level.

        * convert to lines
        * remove lines out of page
        * remove transformed text: text direction is not (1, 0) or (0, -1)
        * remove empty lines

        Args:
            float_image_ignorable_gap (float): Regarded as float image if the intersection exceeds this value.
            line_overlap_threshold (float): minimum overlap for checking duplicate lines.

        .. note::
            The block structure extracted from ``PyMuPDF`` might be unreasonable, e.g. 
            * one real paragraph is split into multiple blocks; or
            * one block consists of multiple real paragraphs
        '''
        if not self._instances: return

        # convert to lines
        instances: list[Line] = []
        for block in self._instances:
            if isinstance(block, ImageBlock):
                # Mirror restore() for an image supplied directly by a page
                # backend. Detach floats so they can outlive the raw page.
                if block.is_float_image_block:
                    block.parent = None
                    self._floating_image_blocks.append(block)
                    continue
                block = block.to_text_block()
            if isinstance(block, TextBlock):
                instances.extend(block.lines)
        
        # delete invalid lines
        page_bbox = self.parent.working_bbox
        f = lambda line: line.bbox.intersects(page_bbox) and \
                        not line.white_space_only and (
                            line.is_horizontal_text or line.is_vertical_text)
        instances = list(filter(f, instances))

        instances = [part for line in instances for part in split_initial(line, instances)]

        # delete redundant blanks
        for line in instances: line.strip()

        # detect floating images
        self.reset(instances) \
            ._identify_floating_images(float_image_ignorable_gap, line_overlap_threshold) \
            ._remove_overlapped_lines(line_overlap_threshold)
        # Both passes mark discarded lines by clearing their bounds. Drop
        # those objects before they reach font and section analysis.
        self._instances = [line for line in self._instances if line]


    def assign_to_tables(self, tables: Iterable[TableBlock] | None):
        '''Add blocks (line or sub-table) to associated cells of given tables.

        Args:
            tables: Table blocks in assignment order.
        '''        
        if tables is None: return
        tables = list(tables)
        if not tables: return

        # assign blocks to table region        
        blocks_in_tables = [[] for _ in tables] # type: list[list[Line|TableBlock]]
        blocks = []   # type: list[Line|TableBlock]
        for block in self._instances:
            self._assign_block_to_tables(block, tables, blocks_in_tables, blocks)

        # assign blocks to associated cells
        for table, blocks_in_table in zip(tables, blocks_in_tables):
            # no contents for this table
            if not blocks_in_table: continue
            table.assign_blocks(blocks_in_table)

        # sort in natural reading order and update layout blocks
        blocks.extend(tables)
        self.reset(blocks)


    def collect_stream_lines(self, potential_shadings:list, line_separate_threshold:float, list_not_table=True):
        '''Collect elements in Line level (line or table bbox), which may contained in a stream table region.
        
        Table may exist on the following conditions:

        * blocks in a row don't follow flow layout; or
        * block is contained in potential shading
        
        Args:
            potential_shadings (list): a group of shapes representing potential cell shading
            line_separate_threshold (float): two separate lines if the x-distance exceeds this value
        
        Returns:
            list: A list of Lines. Each group of Lines represents a potential table.
        
        .. note::
            ``PyMuPDF`` may group multi-lines in a row as a text block while each line belongs to different
            cell. So, it's required to deep into line level.
        '''
        # group lines by row: any intersection would be counted as same group
        # NOTE: consider real text direction when all lines have same orientation, i.e. either horizontal or 
        # vertical; otherwise, consider the default direction, i.e. horizontal.
        rows = self.group_by_rows(text_direction=not self.is_mix_text)

        # Tall bullet glyphs can overlap the next baseline. Separate only
        # these candidate groups so adjacent table rows retain their layout.
        if list_not_table:
            refined = []
            for row in rows:
                if len(row) > 2 and any(
                    isinstance(item, Line) and is_list_item(item.text.strip(), numbers=False)
                    for item in row
                ):
                    refined.extend(row.group_by_physical_rows(sorted=True))
                else:
                    refined.append(row)
            rows = refined

        # get sub-lines from block: line or table block
        def sub_line(block):
            return block if isinstance(block, Line) else Line().update_bbox(block.outer_bbox)
        
        # exclude potential shading in white bg-color
        shadings_exclude_white = list(filter(
            lambda shape: not shape.is_determined and shape.color!=rgb_value([1,1,1]), 
            potential_shadings))
        def contained_in_shadings(block):
            for shading in shadings_exclude_white:
                # A page background alone must not turn a complete grid
                # into a new one-cell stream table.
                if isinstance(block, TableBlock) and shading.bbox.contains(self.parent.working_bbox):
                    continue
                if shading.contains(block, threshold=constants.FACTOR_MOST): return True
            return False

        # store text lines in a potential table
        res = []           # type: list[Lines]
        table_lines = []   # type: list[Line]
        def close_table():
            if not table_lines: return
            res.append(Lines(table_lines))
            table_lines.clear()
        
        
        # check row by row 
        ref_pos = None
        cell_layout = isinstance(self.parent, Cell)
        labels = {}
        for index, row in enumerate(rows):

            bbox = row.bbox

            # A large gap ends the previous table before this row. Otherwise
            # a new heading or footer becomes a cell in the preceding grid.
            if table_lines and ref_pos is not None:
                gap = bbox.y0 - ref_pos
                if gap >= 50 or (not cell_layout and starts_statement(rows, index, gap)):
                    close_table()

            # flow layout or not?
            if row.is_flow_layout(line_separate_threshold, cell_layout=cell_layout):
                if table_lines and not cell_layout and statement_label(rows, index):
                    labels[len(res) + 1] = row[0]
                close_table()
            elif list_not_table and bullet_row(row):
                close_table()
            else:
                table_lines.extend([sub_line(block) for block in row])

            # contained in shading or not?
            for block in row:
                if contained_in_shadings(block): table_lines.append(sub_line(block))
            
            # update reference pos
            ref_pos = bbox.y1

        # don't forget last table
        close_table()

        return join_statements(res, labels)


    def parse_block(self, max_line_spacing_ratio:float, line_break_free_space_ratio:float,
                    new_paragraph_free_space_ratio:float, list_not_table=True):
        '''Group lines into text block.'''
        # An initial spanning several rows would join them into a single
        # physical row and scramble their order. Keep it with the first line.
        caps = {}
        if self.parent and not isinstance(self.parent, Cell) and self.is_horizontal_text:
            caps = find_drop_caps(self, self.parent)
        if caps:
            initials = {initial for initial, _ in caps.values()}
            self.reset([line for line in self if line not in initials])
        self.sort_in_reading_order_plus()

        # join lines with similar properties, e.g. spacing, together into text block
        blocks = self._join_lines_vertically(max_line_spacing_ratio, caps)

        # split text block by checking text
        blocks = self._split_text_block_vertically(blocks,
            line_break_free_space_ratio, 
            new_paragraph_free_space_ratio, list_not_table)
        
        if caps:
            for block in blocks:
                if not block.is_text_block:
                    continue
                for line in block.lines:
                    if line in caps:
                        initial, count = caps[line]
                        block.drop_cap = initial.spans[0]
                        block.drop_cap_lines = count
                        break
        self.reset(blocks)


    def parse_text_format(self, rects, delete_end_line_hyphen:bool):
        '''Parse text format with style represented by stroke/fill shapes.
        
        Args:
            rects (Shapes): Potential styles applied on blocks.
            delete_end_line_hyphen (bool): delete hyphen at the end of a line if True.
        '''
        # parse text block style one by one
        for block in filter(lambda e: e.is_text_block, self._instances): 
            block.parse_text_format(rects)

            # adjust word at the end of each line
            block.lines.adjust_last_word(delete_end_line_hyphen)

    
    def parse_spacing(self, *args):
        '''Calculate external and internal space for text blocks:

        - vertical distance between blocks, i.e. paragraph before/after spacing
        - horizontal distance to left/right border, i.e. paragraph left/right indent
        - vertical distance between lines, i.e. paragraph line spacing
        '''
        if not self._instances: return
        self._parse_block_horizontal_spacing(*args)
        self._parse_block_vertical_spacing()
        self._parse_line_spacing()


    def _separators(self):
        """Find isolated column-wide rules between two text paragraphs."""
        result: dict[int, Stroke] = {}
        if isinstance(self.parent, Cell) or len(self) < 2:
            return result
        column = self.parent.working_bbox
        rules = [
            stroke for stroke in self.parent.shapes.strokes
            if not stroke.is_determined and stroke.horizontal and stroke.color != 0xFFFFFF
            and 0 < stroke.width <= 6 and stroke.bbox.width >= column.width * 0.8
        ]
        if not rules:
            return result
        for index, (previous, current) in enumerate(pairwise(self), start=1):
            if not (previous.is_text_block and current.is_text_block
                    and previous.is_horizontal_text and current.is_horizontal_text):
                continue
            # Keep underlines, table borders and strokes inside the text out.
            top = max(previous.bbox.y1, current.bbox.y0 - current.before_space)
            between = [stroke for stroke in rules
                       if stroke.bbox.y0 >= top + 2 and stroke.bbox.y1 <= current.bbox.y0 - 2]
            if len(between) == 1:
                result[index] = between[0]
        return result


    def make_docx(self, doc):
        '''Create page based on parsed block structure. 
        
        Args:
            doc (Document, _Cell): The container to make docx content.
        '''
        def make_table(table_block, pre_table):
            # create dummy paragraph if table before space is set
            # - a minimum line height of paragraph is 0.7pt, so ignore before space if less than this value
            # - but tow adjacent tables will be combined automatically, so adding a minimum dummy paragraph is required
            if table_block.before_space>=constants.MIN_LINE_SPACING or pre_table:
                h = lower_round(table_block.before_space, 1) # round(x,1), but to lower bound
                p = doc.add_paragraph()
                reset_paragraph_format(p, line_spacing=Pt(h))

            # new table            
            table = doc.add_table(rows=table_block.num_rows, cols=table_block.num_cols)
            table.autofit = False
            table.allow_autofit  = False
            table_block.make_docx(table)

        pre_table = False
        cell_layout = isinstance(self.parent, Cell)
        separators = self._separators()
        for index, block in enumerate(self._instances):
            # make paragraphs
            if block.is_text_image_block:
                if index in separators:
                    add_separator(doc, separators[index], self.parent.working_bbox,
                                  block.before_space, block.bbox.y0)
                p = doc.add_paragraph()
                block.make_docx(p)
                if index in separators:
                    p.paragraph_format.space_before = Pt(0)

                pre_table = False # mark block type
            
            # make table
            elif block.is_table_block:
                make_table(block, pre_table)
                pre_table = True # mark block type

                # NOTE: within a cell, there is always an empty paragraph after table,
                # so, delete it right here.
                # https://github.com/dothinking/pdf2docx/issues/76 
                if cell_layout:
                    delete_paragraph(doc.paragraphs[-1])
       
        # NOTE: If a table is at the end of a page, a new paragraph will be automatically 
        # added by the rending engine, e.g. MS Word, which resulting in an unexpected
        # page break. The solution is to never put a table at the end of a page, so add
        # an empty paragraph and reset its format, particularly line spacing, when a table
        # is created.
        for block in self._instances[::-1]:
            # ignore float image block
            if block.is_float_image_block: continue

            # nothing to do if not end with table block
            if not block.is_table_block: break

            # otherwise, add a small paragraph
            p = doc.add_paragraph()
            reset_paragraph_format(p, Pt(constants.MIN_LINE_SPACING)) # a small line height

  
    def plot(self, page):
        '''Plot blocks in PDF page for debug purpose.'''
        for block in self._instances: block.plot(page)                


    # ----------------------------------------------------------------------------------
    # internal methods
    # ----------------------------------------------------------------------------------
    def _identify_floating_images(self, float_image_ignorable_gap:float, line_overlap_threshold:float):
        '''Identify floating image lines and convert to ImageBlock.'''
        pictures = [line for line in self if line.image_spans]
        if not pictures:
            return self

        # A slide split into several pictures has no paragraph flow. Avoid
        # adding the font baseline below each tile or moving a logo. Preserve
        # inline layout when ruling lines could still form cells.
        # Presentation software commonly paints an opaque white page
        # underneath the pictures. It carries no cell boundaries.
        # A near-full-height composite can also be a single image after
        # overlapping tiles were rendered together.
        slide = len(pictures) > 1 or pictures[0].bbox.height >= self.parent.height * 0.9
        if slide and len(pictures) == len(self) and all(
            isinstance(shape, Fill) and shape.color == 0xFFFFFF
            and shape.bbox.contains(self.parent.bbox)
            for shape in self.parent.shapes
        ):
            self.parent.shapes.reset()
            floating = {id(line) for line in pictures}
        else:
            gap = float_image_ignorable_gap
            groups = self.group_by_connectivity(dx=-gap, dy=-gap)
            floating = {id(line) for group in groups if len(group) > 1 for line in group}

        # Shrinking both boxes by the gap can erase a short caption or tiny
        # icon. An image and its label must never compete as duplicate text.
        # Decide all anchors before clearing any bounds to retain paint order.
        for line in pictures:
            if id(line) in floating or line.spans[0].mrc:
                continue
            if any(other is not line and line.get_main_bbox(other, line_overlap_threshold)
                   for other in self):
                floating.add(id(line))

        for line in pictures:
            if id(line) not in floating and not line.spans[0].mrc:
                continue
            float_image = ImageBlock().from_image(line.spans[0])
            float_image.set_float_image_block()
            self._floating_image_blocks.append(float_image)
            line.update_bbox((0, 0, 0, 0))

        return self

    def _remove_overlapped_lines(self, line_overlap_threshold:float):
        '''Delete overlapped lines. 
        NOTE: Don't run this method until floating images are excluded.
        '''
        def overlaps(a, b):
            return a.get_main_bbox(b, threshold=line_overlap_threshold)

        for group in self._group_neighbors(overlaps, 1):
            if len(group) < 2:
                continue
            # Connected components can include lines that never overlap each
            # other. Check each against a surviving line, largest first.
            kept: list[Line] = []
            for line in reversed(sorted(group, key=lambda item: item.bbox.get_area())):
                for other in kept:
                    if not overlaps(other, line):
                        continue
                    if not other._fill_gap(line):
                        if line.raw_text.strip() not in other.raw_text:
                            continue
                        logger.warning('Skipping overlapping line at %s', tuple(line.bbox))
                    line.update_bbox((0, 0, 0, 0))
                    break
                else:
                    kept.append(line)

        return self



    @staticmethod
    def _assign_block_to_tables(block, tables:list, blocks_in_tables:list, blocks:list):
        '''Assign block (line or table block) to contained table region ``blocks_in_tables``,
        or out-of-table ``blocks``.'''
        for table, blocks_in_table in zip(tables, blocks_in_tables):
            # fully contained in a certain table with margin
            if table.contains(block, threshold=constants.FACTOR_MAJOR):
                blocks_in_table.append(block)
                break
            
            # not possible in current table, then check next table
            elif not table.bbox.intersects(block.bbox): 
                continue
        
        # Now, this block is out of all table regions
        else:
            blocks.append(block)


    def _join_lines_vertically(self, max_line_spacing_ratio:float, starts=()):
        '''Create text blocks by merge lines with same properties (spacing, font, size) in 
        vertical direction. At this moment, the block instance is either Line or TableBlock.
        '''
        idx0, idx1 = (1, 3) if self.is_horizontal_text else (0, 2)
        def get_v_bdy(block):
            '''Coordinates of block top and bottom boundaries.'''
            bbox = block.bbox
            return bbox[idx0], bbox[idx1]

        def vertical_distance(block1, block2):
            u0, u1 = get_v_bdy(block1)
            v0, v1 = get_v_bdy(block2)
            return round(v0-u1, 2)
        
        def line_height(line:Line):
            '''The height of line span with most characters.'''
            span = max(line.spans, key=lambda s: len(s.text))
            h = span.bbox.height if line.is_horizontal_text else span.bbox.width
            return round(h, 2)

        def display_size_change(first, second):
            # A single line spacing cannot fit both a large display title
            # and its byline. Keep inline changes within the same row.
            small, large = sorted((line_height(first), line_height(second)))
            return large >= 14 and large >= 1.8 * small

        def common_vertical_spacing():
            """A frequent overlap is not a negative paragraph gap."""
            if len(self) < 2:
                return 0.0
            gaps = [vertical_distance(first, second) for first, second in pairwise(self)]
            modes = multimode(gaps)
            if len(modes) == 1 or len(modes) == len(gaps) or modes[0] <= 0:
                return max(0.0, modes[0])

            # Line boxes vary by a few tenths of a point with the glyphs.
            # When repeated gaps tie, favor the one with more neighbors.
            # Sorting once bounds the work even if many gaps have two votes.
            gaps.sort()

            def support(gap):
                if gap <= 0:
                    return 0
                start = bisect_left(gaps, round(gap - 0.3, 2))
                return bisect_right(gaps, round(gap + 0.3, 2)) - start

            return max(modes, key=support)

        # create text block based on lines
        blocks: list[TextBlock | TableBlock] = []
        lines = []  # type: list[Line]
        def close_text_block():
            if not lines: return
            block = TextBlock()
            block.add(lines)
            if lines[0].heading and not isinstance(self.parent, Cell):
                block.heading_level = lines[0].heading[1]
            blocks.append(block)
            lines.clear()

        # check line by line
        ref_dis = common_vertical_spacing()
        for block in self._instances:
            
            # if current is a table block:
            # - finish previous text block; and
            # - add this table block directly 
            if isinstance(block, TableBlock):
                close_text_block()
                blocks.append(block)
            
            # check two adjacent text lines
            else:
                ref_line = lines[-1] if lines else None

                # first line or in same row with previous line: needn't to create new text block
                if block in starts or block.tab_leader or (ref_line and ref_line.tab_leader):
                    start_new_block = True
                elif ref_line and (block.heading or ref_line.heading) and not isinstance(self.parent, Cell):
                    start_new_block = block.heading != ref_line.heading
                elif not ref_line or ref_line.in_same_row(block):
                    start_new_block = False
                
                # image line: create new text block
                elif block.image_spans or ref_line.image_spans:
                    start_new_block = True
                
                # Opposite edges can hold consecutive labels with distinct
                # directions. Reflow would attach one label to the other.
                elif (block.is_horizontal_text and ref_line.is_horizontal_text
                      and (block.bbox.x0 > ref_line.bbox.x1 or block.bbox.x1 < ref_line.bbox.x0)
                      and (block.first_strong_direction == "rtl" or ref_line.first_strong_direction == "rtl")):
                    start_new_block = True

                # OCR bounds are close to the painted ink. Do not join a
                # separated title and its body into one widely spaced line.
                elif (block.recognized and ref_line.recognized
                      and vertical_distance(ref_line, block) > 0.75 * line_height(ref_line)):
                    start_new_block = True

                elif display_size_change(ref_line, block):
                    start_new_block = True

                # lower than common line spacing: needn't to create new text block
                elif vertical_distance(ref_line, block)<=ref_dis+1.0 and \
                    ref_dis<=max_line_spacing_ratio*line_height(ref_line):
                    start_new_block = False
                
                else:
                    start_new_block = True
                
                if start_new_block: close_text_block()
                lines.append(block)

        # don't forget last group
        close_text_block()
       
        return blocks


    @staticmethod
    def _split_text_block_vertically(instances:list, line_break_free_space_ratio:float,
                                     new_paragraph_free_space_ratio:float, list_not_table=True):
        '''Split text block into separate paragraph based on punctuation of sentence.

        .. note::
            Considered only normal reading direction, from left to right, from top
            to bottom.
        '''
        blocks: list[TextBlock | TableBlock] = []
        for block in instances:

            # add block if this isn't a text block
            if not block.is_text_block or block.heading_level:
                blocks.append(block)
                continue
            
            # add split blocks if necessary
            lines_list = block.lines.split_vertically_by_text(line_break_free_space_ratio, 
                                                                new_paragraph_free_space_ratio, list_not_table)
            if len(lines_list)==1:
                blocks.append(block)
            else:
                for lines in lines_list:
                    text_block = TextBlock()
                    text_block.add(lines)
                    blocks.append(text_block)

        return blocks


    def _parse_block_horizontal_spacing(self, *args):
        '''Calculate external horizontal space for text blocks, i.e. alignment mode and left spacing 
        for paragraph in docx:
        
            - horizontal block -> take left boundary as reference
            - vertical block   -> take bottom boundary as reference
        '''
        # bbox of blocks
        # - page level, e.g. blocks in top layout
        # - table level, e.g. blocks in table cell
        bbox = self.parent.working_bbox

        for block in self._instances:
            block.parse_horizontal_spacing(bbox, *args)
            if isinstance(self.parent, Cell):
                self.parent.fit_label(block, bbox.width)


    def _parse_block_vertical_spacing(self):
        '''Calculate external vertical space for text blocks, i.e. before/after space in docx.
        
        The vertical spacing is determined by the vertical distance to previous block.
        For the first block, the reference position is top margin.

        It's easy to set before-space or after-space for a paragraph with ``python-docx``,
        so, if current block is a paragraph, set before-space for it; if current block is 
        not a paragraph, e.g. a table, set after-space for previous block (generally, 
        previous block should be a paragraph).
        '''
        # bbox of blocks
        # - page level, e.g. blocks in top layout
        # - table level, e.g. blocks in table cell
        bbox = self.parent.working_bbox

        # check text direction for vertical space calculation:
        # - normal reading direction (from left to right)    -> the reference boundary is top border, i.e. bbox[1].
        # - vertical text direction, e.g. from bottom to top -> left border bbox[0] is the reference
        idx = 1 if self.is_horizontal_text else 0

        ref_block = self._instances[0]
        ref_pos = bbox[idx]

        for block in self._instances:

            # NOTE: the table bbox is counted on center-line of outer borders, so a half of top border
            # size should be excluded from the calculated vertical spacing
            if block.is_table_block:
                dw = block[0][0].border_width[0] / 2.0 # use top border of the first cell
            
            else:
                dw = 0.0

            start_pos = block.bbox[idx] - dw
            para_space = start_pos-ref_pos

            # modify vertical space in case the block is out of bottom boundary
            dy = max(block.bbox[idx+2]-bbox[idx+2], 0.0)
            para_space -= dy
            para_space = max(para_space, 0.0) # ignore negative value

            # ref to current (paragraph): set before-space for paragraph
            if block.is_text_block:
                # spacing before this paragraph
                block.before_space = para_space

            # if ref to current (image): set before-space for paragraph
            elif block.is_inline_image_block:
                block.before_space = para_space

            # ref (paragraph/image) to current: set after-space for ref paragraph        
            elif ref_block.is_text_block or ref_block.is_inline_image_block:
                ref_block.after_space = para_space

            # situation with very low probability, e.g. ref (table) to current (table)
            # we can't set before space for table in docx, but the tricky way is to
            # create an empty paragraph and set paragraph line spacing and before space
            else:
                # let para_space>=1 Pt to accommodate the dummy paragraph if not the first block
                block.before_space = max(para_space, int(block!=self._instances[0])*constants.MINOR_DIST)

            # update reference block        
            ref_block = block
            ref_pos = ref_block.bbox[idx+2] + dw # assume same bottom border with top one

        # NOTE: when a table is at the end of a page, a dummy paragraph with a small line spacing 
        # is added after this table, to avoid unexpected page break. Accordingly, this extra spacing 
        # must be remove in other place, especially the page space is run out.
        # Here, reduce the last row of table.
        block = self._instances[-1]
        if block.is_table_block: block[-1].height -= constants.MINOR_DIST


    def _parse_line_spacing(self):
        '''Calculate internal vertical space for text blocks, i.e. paragraph line spacing in docx.

        .. note::
            Run parsing block vertical spacing in advance.
        '''
        def is_exact_line_spacing(block):
            '''check line spacing type based on parsed font metrics of text span:
            exact line spacing if no standard line height is extracted
            '''
            for line in block.lines:
                absent_line_heights = list(not span.is_valid_line_height \
                                        for span in line.spans if isinstance(span, TextSpan))
                if any(absent_line_heights): return True
            return False

        for block in self._instances:
            if not block.is_text_block: continue
            
            if is_exact_line_spacing(block):
                block.line_space_type = 0
                block.parse_exact_line_spacing()
                self._fit_cell_label(block)
            else:
                block.parse_relative_line_spacing()

    def _fit_cell_label(self, block):
        """Keep a single label within its row or above a nested grid.

        PDF glyph bounds can be taller than the space between two rules.
        Using that full height as Word's exact line spacing shifts a nested
        table down and can clip its last row.
        """
        if not isinstance(self.parent, Cell) or block is not self[0]:
            return
        if not block.is_horizontal_text or block.row_count != 1:
            return
        bounds = self.parent.working_bbox
        if len(self) == 1:
            bottom = bounds.y1
        elif self[1].is_table_block:
            bottom = self[1].bbox.y0 - self[1][0][0].border_width[0] / 2
        else:
            return
        available = bottom - bounds.y0 - block.before_space - block.after_space
        if available >= block.line_space:
            return
        size = max((span.size for line in block.lines for span in line.spans
                    if isinstance(span, TextSpan)), default=0)
        if size and available >= size:
            block.line_space = available
