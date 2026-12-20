# -*- coding: utf-8 -*-

'''Collection of :py:class:`~pdf2docx.layout.Section` instances.
'''

from docx.enum.section import WD_SECTION
from docx.shared import Pt
from ..common.Collection import BaseCollection
from ..common.docx import add_section, first_paragraph_after, reset_paragraph_format, current_section
from .Section import Section
from ..common import constants


class Sections(BaseCollection):

    def restore(self, raws:list):
        """Restore sections from source dicts."""        
        self.reset()
        for raw in raws:
            section = Section().restore(raw)
            self.append(section)
        return self
    

    def parse(self, **settings):
        '''Parse layout under section level.'''
        for section in self: section.parse(**settings)
        return self


    def make_docx(self, doc):
        '''Create sections in docx.'''        
        if not self:
            # Pages containing only floating pictures still need an anchor.
            if self.parent.float_images:
                paragraph = doc.add_paragraph()
                reset_paragraph_format(paragraph, line_spacing=Pt(constants.MIN_LINE_SPACING))
                for image in self.parent.float_images:
                    image.make_docx(paragraph)
            return

        # The last body element before the section properties marks this page.
        if self.parent.float_images:
            previous = doc.element.body.sectPr.getprevious()

        def create_dummy_paragraph_for_section(section):
            p = doc.add_paragraph()
            line_height = min(section.before_space, 11)
            pf = reset_paragraph_format(p, line_spacing=Pt(line_height))
            pf.space_after = Pt(section.before_space-line_height)
            return p

        # ---------------------------------------------------
        # first section
        # ---------------------------------------------------
        # vertical position: add dummy paragraph only if before space is required
        section = self[0]
        if section.before_space > constants.MINOR_DIST:
            if self.parent.line_number_start is not None:
                # A blank first paragraph can swallow a custom numbering
                # start in Word readers. Put that space in the margin.
                current_section(doc).top_margin = Pt(self.parent.margin[2] + section.before_space)
            else:
                spacer = create_dummy_paragraph_for_section(section)
                # An empty spacer carrying floating artwork before columns
                # can make Writer reuse this page's footer on the next page.
                # Keep page-relative coordinates and attach to the title.
                if (self.parent.float_images and self.parent.running and len(self) > 1
                        and section.num_cols == 1 and section[0].blocks
                        and section[0].blocks[0].is_text_block):
                    previous = spacer._p
        
        # create first section
        if section.num_cols > 1 and section.before_space > constants.MINOR_DIST:
            add_section(doc, WD_SECTION.CONTINUOUS)
        section.make_docx(doc)

        # ---------------------------------------------------
        # more sections
        # ---------------------------------------------------
        for section in self[1:]:
            # Section separators can discard paragraph spacing on import.
            # Apply the gap to the preceding content, including inline images.
            add_section(doc, WD_SECTION.CONTINUOUS, gap=section.before_space)

            # section content
            section.make_docx(doc)

        # ---------------------------------------------------
        # create floating images
        # ---------------------------------------------------
        # lazy: assign all float images to first paragraph of current page
        if self.parent.float_images:
            anchor = first_paragraph_after(doc, previous)
            for image in self.parent.float_images:
                image.make_docx(anchor)


    def plot(self, page):
        '''Plot all section blocks for debug purpose.'''
        for section in self: 
            for column in section:
                column.plot(page, stroke=(1,1,0), width=1.5) # column bbox
                column.blocks.plot(page) # blocks