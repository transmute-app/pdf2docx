'''Common methods.'''

from enum import Enum
import random
from collections.abc import Iterable, Sequence
from pymupdf import IRect, Rect
from pymupdf.utils import getColorList, getColorInfoList


def rect_coords(rect: Rect | IRect | Sequence[float]) -> tuple[float, float, float, float]:
    """Return the four native coordinates in PDF order without normalizing the box."""
    if isinstance(rect, (Rect, IRect)):
        return rect.x0, rect.y0, rect.x1, rect.y1
    # Pixmap.irect is a tuple on some PyMuPDF versions.
    x0, y0, x1, y1 = rect
    return x0, y0, x1, y1


class BlockType(Enum):
    '''Block types.'''
    UNDEFINED = -1
    TEXT = 0
    IMAGE = 1
    LATTICE_TABLE = 2
    STREAM_TABLE = 3
    FLOAT_IMAGE = 4


class RectType(Enum):
    '''Shape type in context.'''
    HIGHLIGHT = 1
    UNDERLINE = 1<<1
    STRIKE = 1<<2
    HYPERLINK = 1<<3
    BORDER = 1<<4
    SHADING = 1<<5


class TextDirection(Enum):
    '''Text direction.
    * LEFT_RIGHT: from left to right within a line, and lines go from top to bottom
    * BOTTOM_TOP: from bottom to top within a line, and lines go from left to right
    * TOP_BOTTOM: from top to bottom within a line, and lines go from right to left
    * MIX       : a mixture of recognized directions
    * IGNORE    : unsupported direction
    '''
    IGNORE     = -1
    LEFT_RIGHT = 0
    BOTTOM_TOP = 1
    MIX        = 2
    TOP_BOTTOM = 3


def snap_direction(direction: tuple[float, float]) -> tuple[float, float]:
    """Ignore up to two points of baseline drift per thousand points.

    A nearly axis-aligned unit vector can otherwise make all the text in a
    rotated label disappear. Preserve the sign for subsequent page rotation.
    """
    x, y = direction
    if abs(y) <= 0.002 and abs(abs(x) - 1) <= 1e-5:
        return (1.0 if x > 0 else -1.0, 0.0)
    if abs(x) <= 0.002 and abs(abs(y) - 1) <= 1e-5:
        return (0.0, 1.0 if y > 0 else -1.0)
    return direction


class TextAlignment(Enum):
    '''Text alignment.

    .. note::
        The difference between ``NONE`` and ``UNKNOWN``: 

        * NONE: none of left/right/center align -> need TAB stop
        * UNKNOWN: can't decide, e.g. single line only
    '''
    NONE    = -1
    UNKNOWN = 0
    LEFT    = 1
    CENTER  = 2
    RIGHT   = 3
    JUSTIFY = 4


class IText:
    '''Text related interface considering text direction.'''
    @property
    def text_direction(self):
        '''Text direction is from left to right by default.'''
        return TextDirection.LEFT_RIGHT

    @property
    def is_horizontal_text(self):
        '''Check whether text direction is from left to right.'''
        return self.text_direction == TextDirection.LEFT_RIGHT or \
                self.text_direction == TextDirection.MIX

    @property
    def is_vertical_text(self):
        """Check whether the baseline runs vertically in either direction."""
        return self.text_direction in (TextDirection.BOTTOM_TOP, TextDirection.TOP_BOTTOM)

    @property
    def inline_axis(self):
        """Start and end rectangle indexes and sign along the reading direction."""
        direction = self.text_direction
        if direction == TextDirection.BOTTOM_TOP:
            return 3, 1, -1
        if direction == TextDirection.TOP_BOTTOM:
            return 1, 3, 1
        return 0, 2, 1

    @property
    def is_mix_text(self):
        '''Check whether text direction is either from left to 
        right or from bottom to top.'''
        return self.text_direction == TextDirection.MIX


class lazyproperty:
    '''Calculate only once and cache property value.'''
    def __init__(self, func):
        self.func = func

    def __get__(self, instance, cls):
        if instance is None:
            return self
        else:
            value = self.func(instance)
            setattr(instance, self.func.__name__, value)
            return value


# -------------------------
# methods
# -------------------------
def is_number(str_number):
    '''Whether can be converted to a float.'''
    try:
        float(str_number)
    except ValueError:
        return False
    else:
        return True


def flatten(items, klass):
    '''Yield items from any nested iterable.'''
    for item in items:
        if isinstance(item, Iterable) and not isinstance(item, klass):
            yield from flatten(item, klass)
        else:
            yield item


def lower_round(number:float, ndigits:int=0):
    '''Round number to lower bound with specified digits, e.g. lower_round(1.26, 1)=1.2'''
    n = 10.0**ndigits
    return int(n*number) / n


def decode(s: str) -> str:
    """Recover font names exposed as byte values, preserving native Unicode."""
    if s.isascii():
        return s
    try:
        raw = s.encode("latin-1")
    except UnicodeEncodeError:
        return s
    for encoding in ("utf-8", "gbk", "gb2312"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return s


# -------------------------
# color methods
# -------------------------
def rgb_component_from_name(name:str=''):
    '''Get a named RGB color (or random color) from fitz predefined colors, e.g. 'red' -> (1.0,0.0,0.0).'''
    # get color index
    if name and name.upper() in getColorList():
        pos = getColorList().index(name.upper())
    else:
        pos = random.randint(0, len(getColorList())-1)

    c = getColorInfoList()[pos]
    return (c[1] / 255.0, c[2] / 255.0, c[3] / 255.0)


def rgb24(color: int) -> int:
    """Read the RGB channels of a packed RGB or signed/unsigned ARGB color.

    Some MuPDF releases exposed opaque black as -16777216 (0xff000000).
    Opacity is handled separately when filtering the PDF text layer.
    """
    return color & 0xFFFFFF


def rgb_component(srgb: int):
    """Split a packed PDF color into red, green and blue byte values."""
    return [(srgb >> shift) & 255 for shift in (16, 8, 0)]


def rgb_to_value(rgb: Iterable[float]) -> int:
    """Pack normalized channels without letting out-of-gamut values spill into a neighbor."""
    result = 0
    for channel in rgb:
        result = (result << 8) | max(0, min(255, int(channel * 255)))
    return result


def cmyk_to_rgb(c:float, m:float, y:float, k:float, cmyk_scale:float=100):
    '''CMYK components to GRB value.'''
    r = (1.0 - c / float(cmyk_scale)) * (1.0 - k / float(cmyk_scale))
    g = (1.0 - m / float(cmyk_scale)) * (1.0 - k / float(cmyk_scale))
    b = (1.0 - y / float(cmyk_scale)) * (1.0 - k / float(cmyk_scale))
    res = rgb_to_value([r, g, b]) # type: int
    return res


def rgb_value(components: Sequence[float]) -> int:
    '''Gray/RGB/CMYK mode components to color value.'''
    num = len(components)
    # CMYK mode
    if num==4:
        c, m, y, k = map(float, components)
        color = cmyk_to_rgb(c, m, y, k, cmyk_scale=1.0)
    # RGB mode
    elif num==3:
        r, g, b = map(float, components)
        color = rgb_to_value([r, g, b])
    # gray mode
    elif num==1:
        g = float(components[0])
        color = rgb_to_value([g,g,g])    
    else:
        color = 0

    return color


# -------------------------
# pdf plot
# -------------------------
def new_page(doc, width:float, height:float, title:str):
    '''Insert a new page with given title.

    Args:
        doc (fitz.Document): pdf document object.
        width (float): Page width.
        height (float): Page height.
        title (str): Page title shown in page.
    '''
    # insert a new page
    page = doc.new_page(width=width, height=height)    

    # plot title at the top-left corner
    gray = rgb_component_from_name('gray')
    page.insert_text((5, 16), title, color=gray, fontsize=15)

    return page


def debug_plot(title:str, show=True):
    '''Plot the returned objects of inner function.

    Args:
        title (str): Page title.
        show (bool, optional): Don't plot if show==False. Default to True.

    .. note::
        Prerequisite of the inner function: 
            - the first argument is a :py:class:`~pdf2docx.page.BasePage` instance.
            - the last argument is configuration parameters in ``dict`` type.
    '''
    def wrapper(func):
        def inner(*args, **kwargs):
            # execute function
            objects = func(*args, **kwargs)

            # check if plot page
            page = args[0] # BasePage object
            debug = kwargs.get('debug', False)
            doc = kwargs.get('debug_doc', None)

            if show and objects and debug and doc is not None:                
                # create a new page
                debug_page = new_page(doc, page.width, page.height, title)
                # plot objects, e.g. text blocks, shapes, tables...
                objects.plot(debug_page)

            return objects
        return inner
    return wrapper

# Standalone list markers, including LibreOffice's private-use Symbol bullet.
_BULLETS = frozenset("•‣⁃⁌⁍∙◉○●◘◦☙❥❧⦾⦿▪\uf0b7")


def is_list_item(text, bullets=True, numbers=True):
    """Return a matching marker, normalizing the private-use bullet to Unicode."""
    if not isinstance(text, str) or not text:
        return None
    if len(text) == 1:
        if bullets is True and text in _BULLETS:
            return "•" if text == "\uf0b7" else text
        if bullets and bullets is not True and ord(text) in bullets:
            return text
    if numbers and text.isascii() and text.isdigit():
        return text
    return None
