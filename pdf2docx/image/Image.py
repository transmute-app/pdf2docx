# -*- coding: utf-8 -*-

'''Image object.

Data structure defined in link https://pymupdf.readthedocs.io/en/latest/textpage.html::

    {
        'type': 1,
        'bbox': (x0,y0,x1,y1),
        'width': w,
        'height': h,
        'image': b'',

        # --- discard properties ---
        'ext': 'png',
        'colorspace': n,
        'xref': xref, 'yref': yref, 'bpc': bpc
    }
'''

import base64
from io import BytesIO
from ..common import docx
from ..common.Element import Element


class Image(Element):
    '''Base image object.'''

    def __init__(self, raw: dict | None = None):
        if raw is None: raw = {}        
        self.width = raw.get('width', 0.0)
        self.height = raw.get('height', 0.0)
        self.mrc = raw.get('mrc')
        self.description = raw.get('description', '')
        self.rotation = raw.get('rotation', 0)
        self.flip_v = raw.get('flip_v', False)

        # source image bytes
        # - image bytes passed from PyMuPDF -> use it directly
        # - base64 encoded string restored from json file -> encode to bytes and decode with base64 -> image bytes 
        image = raw.get('image', b'')
        self.image = image if isinstance(image, bytes) else base64.b64decode(image.encode())
        
        super().__init__(raw)


    @property
    def text(self):
        '''Get an image placeholder ``<image>``.'''
        return '<image>'


    def from_image(self, image):
        '''Update with image block/span.
        
        Args:
            image (Image): Target image block/span.
        '''
        self.width = image.width
        self.height = image.height
        self.mrc = image.mrc
        self.description = image.description
        self.rotation = image.rotation
        self.flip_v = image.flip_v
        self.image = image.image
        self.update_bbox(image.bbox)
        return self


    def store(self):
        '''Store image with base64 encode.

        * Encode image bytes with base64 -> base64 bytes
        * Decode base64 bytes -> str -> so can be serialized in json format
        '''
        res = super().store()
        res.update({
            'width': self.width,
            'height': self.height,
            'mrc': self.mrc,
            'description': self.description,
            'rotation': self.rotation,
            'flip_v': self.flip_v,
            'image': base64.b64encode(self.image).decode() # serialize image with base64
        })

        return res


    def plot(self, page, stroke: tuple = (1, 0, 0), width: float = 0.5,
             fill: tuple | None = None, dashes: str | None = None, *, color: tuple | None = None):
        """Draw the image bounds and diagonals. Accept the original color keyword."""
        if color is not None:
            stroke = color
        page.draw_line(self.bbox.tl, self.bbox.br, color=stroke, width=width, dashes=dashes)
        page.draw_line(self.bbox.bl, self.bbox.tr, color=stroke, width=width, dashes=dashes)
        super().plot(page, stroke, width, fill, dashes)


    def make_docx(self, paragraph):
        '''Add image span to a docx paragraph.'''
        docx.add_image(paragraph, BytesIO(self.image), self.bbox.x0, self.bbox.y0,
                       self.bbox.width, self.bbox.height, rotation=self.rotation,
                       flip_v=self.flip_v, description=self.description)


    def make_anchor(self, paragraph):
        """Position the picture in page coordinates, retaining the PDF transform."""
        docx.add_float_image(
            paragraph, BytesIO(self.image), self.bbox.width, self.bbox.x0, self.bbox.y0,
            height=self.bbox.height, rotation=self.rotation, flip_v=self.flip_v, mrc=self.mrc,
            description=self.description,
        )
