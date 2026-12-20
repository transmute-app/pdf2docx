"""Keep rotated credit lines with a photo instead of inferring table cells."""

from ..common.share import RectType
from ..shape.Shape import Fill


def _along_edge(strip, image):
    """A narrow backing strip just inside the left or right edge of a photo."""
    if strip.width > image.width * 0.18 or strip.height > image.height:
        return False
    if (strip & image).get_area() < 0.9 * strip.get_area():
        return False
    return min(abs(strip.x0 - image.x0), abs(strip.x1 - image.x1)) <= max(3, strip.width)


def take_photo_labels(page):
    pictures = page.blocks.floating_image_blocks
    if not pictures:
        return []
    vertical = {line for line in page.blocks if line.is_vertical_text and not line.image_spans}
    if not vertical:
        return []

    labels = []
    backgrounds = set()
    for fill in page.shapes:
        strip = fill.bbox
        if not isinstance(fill, Fill) or strip.height < 3 * strip.width or strip.is_empty:
            continue
        if not any(strip.contains(line.bbox) for line in vertical):
            continue
        if not any(_along_edge(strip, image.bbox) for image in pictures):
            continue
        # Avoid stealing a grid heading, a hyperlink or a mixed-direction label.
        if any(shape is not fill and shape.bbox.intersects(strip) for shape in page.shapes):
            continue
        lines = [b for b in page.blocks if strip.intersects(b.bbox)]
        if not 1 <= len(lines) <= 2 or not all(line in vertical and strip.contains(line.bbox)
                                                for line in lines):
            continue
        if (max(line.bbox.height for line in lines) < 0.65 * strip.height
                or any(span.color == fill.color for line in lines for span in line.spans)):
            continue

        for line in lines:
            for span in line.spans:
                span.style.append({"type": RectType.HIGHLIGHT.value, "color": fill.color})
            labels.append(line)
        backgrounds.add(fill)
    if labels:
        page.blocks.reset([line for line in page.blocks if line not in labels])
        page.shapes.reset([shape for shape in page.shapes if shape not in backgrounds])
    return labels
