# -*- coding: utf-8 -*-

'''A group of Line objects.
'''


from bisect import bisect_right
import string
from unicodedata import bidirectional
from .Line import Line, bullet_row
from .TextSpan import TextSpan
from ..image.ImageSpan import ImageSpan
from ..common.Collection import ElementCollection
from ..common.share import TextAlignment
from ..common import constants


class Lines(ElementCollection[Line]):
    '''Collection of text lines.'''

    @property
    def unique_parent(self):
        '''Whether all contained lines have same parent.'''
        if not bool(self): return False

        first_line = self._instances[0]
        return all(line.same_source_parent(first_line) for line in self._instances)


    def restore(self, raws:list):
        '''Construct lines from raw dicts list.'''
        for raw in raws:
            line = Line(raw)
            self.append(line)
        return self


    def text(self):
        '''For debugging.'''
        return '\n'.join([line.text for line in self])


    @property
    def image_spans(self):
        '''Get all ImageSpan instances.'''
        spans = []
        for line in self._instances:
            spans.extend(line.image_spans)
        return spans

    
    @staticmethod
    def _indent_after_label(rows, index, height, ratio):
        """A salutation can introduce prose without ending in a full stop."""
        if not 0 < index < len(rows) - 1:
            return False
        previous, first, continuation = rows[index - 1:index + 2]
        if len(first) != 1 or len(continuation) != 1 or not first[0].is_horizontal_text:
            return False
        # Require a real first-line indent, followed by a return to the
        # label's left edge. A narrower or uniformly inset list is different.
        left = continuation[0].bbox.x0
        return (abs(previous[0].bbox.x0 - left) <= 0.25 * height
                and first[0].bbox.x0 - left >= max(constants.MINOR_DIST, ratio * height)
                and first[0].bbox.x1 > previous[-1].bbox.x1)


    def split_vertically_by_text(self, line_break_free_space_ratio:float,
                                 new_paragraph_free_space_ratio:float, list_not_table=True):
        '''Split lines into separate paragraph by checking text. The parent text block consists of 
        lines with similar line spacing, while lines in other paragraph might be counted when the
        paragraph spacing is relatively small. So, it's necessary to split those lines by checking
        the text contents.

        .. note::
            Considered only normal reading direction, from left to right, from top
            to bottom.
        '''
        rows = self.group_by_physical_rows()

        bullets = set()
        for index, row in enumerate(rows):
            row.sort_in_line_order()
            if list_not_table and bullet_row(row):
                bullets.add(index)
                # Word may substitute a font without the private-use glyph.
                # Use the ordinary Unicode bullet in the item's text font.
                for span in row[0].spans:
                    if span.text.strip() == "\uf0b7":
                        span.font = row[1].spans[0].font
                        span.text = span.text.replace("\uf0b7", "•")
                        for char in span.chars:
                            char.c = char.c.replace("\uf0b7", "•")

        num = len(rows)
        if num < 2:
            return rows

        # standard row width with first row excluded, considering potential indentation of fist line
        W = max(row[-1].bbox[2]-row[0].bbox[0] for row in rows[1:])
        H = sum(row[0].bbox[3]-row[0].bbox[1] for row in rows) / num

        # check row by row
        res = []
        lines = Lines()
        punc = tuple(constants.SENTENCE_END_PUNC)
        follows_label = False
        start_of_para = end_of_para = False # start/end of paragraph
        start_of_sen = end_of_sen = False   # start/end of sentence
        for index, row in enumerate(rows):
            ending = row[-1].text.rstrip()
            end_of_sen = ending.endswith(punc)
            w =  row[-1].bbox[2]-row[0].bbox[0]

            if index in bullets or (follows_label and self._indent_after_label(
                    rows, index, H, new_paragraph_free_space_ratio)):
                start_of_para = True
            
            # end of a sentense and free space at the end -> end of paragraph
            elif end_of_sen and w/W <= 1.0-line_break_free_space_ratio:
                end_of_para = True

            # start of sentence and free space at the start -> start of paragraph
            elif start_of_sen and (W-w)/H >= new_paragraph_free_space_ratio:
                start_of_para = True

            # take action
            if end_of_para:
                lines.extend(row)
                res.append(lines)
                lines = Lines()
            elif start_of_para:
                if lines:
                    res.append(lines)
                lines = Lines()
                lines.extend(row)
            else:
                lines.extend(row)

            # for next round
            follows_label = ending.endswith((":", "："))
            start_of_sen = end_of_sen
            start_of_para = end_of_para = False
        
        # close the action
        if lines: res.append(lines)

        return res


    def adjust_last_word(self, delete_end_line_hyphen:bool):
        '''Adjust word at the end of line:
        # - it might miss blank between words from adjacent lines
        # - it's optional to delete hyphen since it might not at the the end 
           of line after conversion
        '''
        punc_ex_hyphen = ''.join(c for c in string.punctuation if c!='-')
        def is_end_of_english_word(c):
            return c.encode().isalnum() or (c and c in punc_ex_hyphen)
        
        for i, line in enumerate(self._instances[:-1]):
            # last char in this line
            end_span = line.spans[-1]
            if not isinstance(end_span, TextSpan): continue
            end_chars = end_span.chars
            if not end_chars: continue 
            end_char = end_chars[-1]

            # first char in next line
            start_span = self._instances[i+1].spans[0]
            if not isinstance(start_span, TextSpan): continue
            start_chars = start_span.chars
            if not start_chars: continue 
            next_start_char = start_chars[0]            

            # delete hyphen if next line starts with lower case letter
            if delete_end_line_hyphen and \
                end_char.c.endswith('-') and next_start_char.c.islower(): 
                end_char.c = '' # delete hyphen in a tricky way


            # add a space if both the last char and the first char in next line are alphabet,  
            # number, or English punctuation (excepting hyphen)
            if is_end_of_english_word(end_char.c) and is_end_of_english_word(next_start_char.c):
                end_char.c += ' ' # add blank in a tricky way
            elif end_char.c and next_start_char.c and not line.in_same_row(self._instances[i+1]):
                # Wrapped Arabic and Hebrew lines also need a separator.
                end, start = end_char.c[-1], next_start_char.c[0]
                if start.isalnum() and (bidirectional(end) in ("R", "AL") or
                                       bidirectional(start) in ("R", "AL")):
                    if end.isalnum() or bidirectional(end) == "NSM" or end in ".,،؛؟:!?":
                        end_char.c += " "


    def parse_text_format(self, shape):
        '''Parse text format with style represented by rectangle shape.
        
        Args:
            shape (Shape): Potential style shape applied on blocks.
        
        Returns:
            bool: Whether a valid text style.
        '''
        flag = False

        for line in self._instances:
            # any intersection in this line?
            expanded_bbox = line.get_expand_bbox(constants.MAJOR_DIST)
            if not shape.bbox.intersects(expanded_bbox): 
                if shape.bbox.y1 < line.bbox.y0: break # lines must be sorted in advance
                continue

            # yes, then try to split the spans in this line
            split_spans = []
            for span in line.spans: 
                # include image span directly
                if isinstance(span, ImageSpan): split_spans.append(span)                   

                # split text span with the format rectangle: span-intersection-span
                else:
                    spans = span.split(shape, line.is_horizontal_text)
                    split_spans.extend(spans)
                    flag = True
                                            
            # update line spans                
            line.spans.reset(split_spans)

        return flag


    def parse_line_break(self, bbox, 
                line_break_width_ratio:float, 
                line_break_free_space_ratio:float):
        '''Whether hard break each line. 

        Args:
            bbox (Rect): bbox of parent layout, e.g. page or cell.
            line_break_width_ratio (float): user defined threshold, break line if smaller than this value.
            line_break_free_space_ratio (float): user defined threshold, break line if exceeds this value.

        Hard line break helps ensure paragraph structure, but pdf-based layout calculation may
        change in docx due to different rendering mechanism like font, spacing. For instance, when
        one paragraph row can't accommodate a Line, the hard break leads to an unnecessary empty row.
        Since we can't 100% ensure a same structure, it's better to focus on the content - add line
        break only when it's necessary to, e.g. short lines.
        '''

        block = self.parent        
        idx0, idx1, sign = block.inline_axis
        block_width = abs(block.bbox[idx1]-block.bbox[idx0])
        layout_width = sign * (bbox[idx1] - bbox[idx0])

        # hard break if exceed the width ratio
        line_break = layout_width <= 0 or block_width <= layout_width * line_break_width_ratio

        # check by each physical row
        rows = self.group_by_physical_rows()
        for lines in rows:
            for line in lines: line.line_break = 0

            # check the end line depending on text alignment
            if block.alignment == TextAlignment.RIGHT:
                end_line = lines[0]
                free_space = abs(block.bbox[idx0]-end_line.bbox[idx0])
            else:
                end_line = lines[-1]
                free_space = abs(block.bbox[idx1]-end_line.bbox[idx1])
            
            if block.alignment == TextAlignment.CENTER: free_space *= 2 # two side space
            
            # break line if 
            # - width ratio lower than the threshold; or 
            # - free space exceeds the threshold
            if line_break or free_space > block_width * line_break_free_space_ratio:
                end_line.line_break = 1
        
        # no break for last row
        for line in rows[-1]: line.line_break = 0


    def parse_tab_stop(self, line_separate_threshold:float):
        '''Calculate tab stops for parent block and whether add TAB stop before each line. 

        Args:
            line_separate_threshold (float): Don't need a tab stop if the line gap less than this value.
        '''
        # set all tab stop positions for parent block
        # Note these values are relative to the left boundary of parent block
        block = self.parent        
        idx0, idx1, sign = block.inline_axis
        def offset(pos):
            # Compare at the same precision as the rounded line boxes.
            # A difference such as 494.4 - 226.3 can fall below its own stop.
            return round(sign * (pos - block.bbox[idx0]), 1)

        positions = set()
        for line in self:
            line.tab_stop = 0
            positions.add(offset(line.bbox[idx0]))
        block.tab_stops = sorted(pos for pos in positions if pos >= constants.MINOR_DIST)
        if not block.tab_stops:
            return

        def tab_position(pos):
            return bisect_right(block.tab_stops, offset(pos))

        # otherwise, set tab stop option for each line
        # Note: it might need more than one tab stops
        # https://github.com/dothinking/pdf2docx/issues/157
        ref = block.bbox[idx0]
        for i, line in enumerate(self._instances):
            # left indentation implemented with tab
            distance = round(sign * (line.bbox[idx0] - ref), 1)
            if distance>line_separate_threshold:
                line.tab_stop = tab_position(line.bbox[idx0])-tab_position(ref)

            # update stop reference position
            if line==self._instances[-1]: break
            ref = line.bbox[idx1] if line.in_same_row(self._instances[i+1]) else block.bbox[idx0]
