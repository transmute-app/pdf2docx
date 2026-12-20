'''
Objects representing PDF path (stroke and filling) extracted by ``page.get_drawings()``.

This method is new since ``PyMuPDF`` 1.18.0, with both pdf raw path and annotations like Line,
Square and Highlight considered.

* https://pymupdf.readthedocs.io/en/latest/page.html#Page.get_drawings
* https://pymupdf.readthedocs.io/en/latest/faq.html#extracting-drawings
'''

from bisect import bisect_left, bisect_right

import pymupdf as fitz
from ..image.ImagesExtractor import ImagesExtractor
from ..common.share import BlockType, lazyproperty
from ..common.Collection import Collection
from .Path import Path


def displayed_drawings(drawings, page):
    """Align original PDF paths with displayed links, layout and rendered pixels."""
    if not drawings or not page.rotation:
        return drawings
    matrix = page.rotation_matrix

    def point(value):
        return tuple(fitz.Point(value) * matrix)

    def transform(item):
        if item[0] == "re":
            return ("re", tuple(fitz.Rect(item[1]) * matrix), *item[2:])
        if item[0] == "qu":
            return ("qu", tuple(point(p) for p in item[1]))
        if item[0] in ("l", "c"):
            return (item[0], *map(point, item[1:]))
        return item

    return [
        {**drawing, "rect": tuple(fitz.Rect(drawing["rect"]) * matrix),
         "items": [transform(item) for item in drawing["items"]]}
        for drawing in drawings
    ]


class Paths(Collection):
    '''A collection of paths.'''

    def restore(self, raws:list):
        '''Initialize paths from raw data get by ``page.get_drawings()``.'''
        rect = (0, 0, self.parent.width, self.parent.height)
        for raw in raws:
            path = Path(raw)
            # ignore path out of page
            if not path.bbox.intersects(rect): continue
            self.append(path)

        return self

    @lazyproperty
    def bbox(self):
        bbox = fitz.Rect()
        for instance in self._instances: bbox |= instance.bbox
        return bbox


    @property
    def is_iso_oriented(self):
        '''It is iso-oriented when all contained segments are iso-oriented.'''
        for instance in self._instances:
            if not instance.is_iso_oriented: return False
        return True


    def plot(self, page):
        '''Plot paths for debug purpose.

        Args:
            page (fitz.Page): ``PyMuPDF`` page.
        '''
        if not self._instances: return
        # make a drawing canvas and plot path
        canvas = page.new_shape()
        for path in self._instances: path.plot(canvas)
        canvas.commit() # commit the drawing shapes to page


    def to_shapes(self):
        '''Convert contained paths to ISO strokes or rectangular fills.

        Returns:
            list: A list of ``Shape`` raw dicts.
        '''
        shapes = []
        for path in self._instances:
            # consider iso-oriented path only
            if not path.is_iso_oriented: continue
            shapes.extend(path.to_shapes())
        return shapes


    def _legend_lines(self):
        """Find short detached strokes between two adjacent boxed labels."""
        boxes = []
        candidates = []
        for path in self:
            items = path.raw.get("items", ())
            if not path.is_stroke or len(items) != 1:
                continue
            item = items[0]
            if item[0] == "re" and path.bbox.height >= 6:
                boxes.append(path.bbox)
            elif (item[0] == "l" and item[1][1] == item[2][1]
                  and 0 < path.raw.get("width", 0) <= 3 and 5 <= path.bbox.width <= 72):
                candidates.append(path)

        if len(boxes) < 2 or not candidates:
            return
        # On dense grids, examine only boxes in the same horizontal band.
        boxes.sort(key=lambda box: box.y0)
        tops = [box.y0 for box in boxes]
        height = max(box.height for box in boxes)
        for path in candidates:
            _, start, end = path.raw["items"][0]
            left, right = sorted((start[0], end[0]))
            y = start[1]
            before = after = False
            for i in range(bisect_right(tops, y - height), bisect_left(tops, y)):
                box = boxes[i]
                if y >= box.y1:
                    continue
                if box.x0 < right and box.x1 > left:
                    break  # inside a label or crossing a border
                if abs((box.y0 + box.y1) / 2 - y) > box.height * 0.2:
                    continue
                before |= 1 < left - box.x1 <= 12
                after |= 1 < box.x0 - right <= 12
            else:
                if before and after:
                    yield path


    def _diagonal_header(self):
        """Find one or two diagonal rules inside a grid's top left cell.

        A diagonal joining two borders opens the contour of the header.
        Treating the outer contour as a picture would hide every ruled
        cell in an otherwise rectangular table from extract_tables().
        """
        diagonals = []
        for path in self:
            if path.is_iso_oriented:
                continue
            items = path.raw["items"]
            if (path.path_type != "s" or len(items) != 1 or items[0][0] != "l"
                    or path.raw.get("width", 0) > 3):
                return None
            diagonals.append(path.bbox)
            if len(diagonals) > 2:
                return None
        if not diagonals:
            return None

        # Require at least two rows and columns. A rule can be drawn as
        # several short rectangles, a stroked rectangle or a line.
        columns, rows = {}, {}
        for shape in self.to_shapes():
            if "bbox" in shape:
                rect = fitz.Rect(shape["bbox"])
            else:
                rect = fitz.Rect(shape["start"], shape["end"]).normalize()
            if rect.height >= 10 and rect.width <= 3:
                x = round((rect.x0 + rect.x1) / 2, 1)
                columns.setdefault(x, []).append((rect.y0, rect.y1))
            if rect.width >= 10 and rect.height <= 3:
                y = round((rect.y0 + rect.y1) / 2, 1)
                rows.setdefault(y, []).append((rect.x0, rect.x1))
        if len(columns) < 3 or len(rows) < 3:
            return None
        left, right = sorted(columns)[:2]
        top, bottom = sorted(rows)[:2]
        header = fitz.Rect(left, top, right, bottom)
        if header.width < 15 or header.height < 12:
            return None
        # Require four real edges. Unrelated grid lines elsewhere in an
        # illustration are insufficient evidence for a table header.
        for edge in (columns[left], columns[right]):
            if not any(a <= top + 2 and b >= bottom - 2 for a, b in edge):
                return None
        for edge in (rows[top], rows[bottom]):
            if not any(a <= left + 2 and b >= right - 2 for a, b in edge):
                return None
        for line in diagonals:
            if (not (header + (-2, -2, 2, 2)).contains(line)
                    or line.width < 0.6 * header.width or line.height < 0.6 * header.height):
                return None
        return header


    def to_shapes_and_images(self,
                             min_svg_gap_dx:float=15,
                             min_svg_gap_dy:float=15,
                             min_w:float=2,
                             min_h:float=2,
                             clip_image_res_ratio:float=3.0, image_settings=None):
        '''Convert paths to iso-oriented shapes or images. The semantic type of path is either
        table/text style or vector graphic. This method is to:
        * detect svg regions -> exist at least one non-iso-oriented path
        * convert svg to bitmap by clipping page
        * convert the rest paths to iso-oriented shapes for further table/text style parsing

        Args:
            min_svg_gap_dx (float): Merge svg if the horizontal gap is less than this value.
            min_svg_gap_dy (float): Merge svg if the vertical gap is less than this value.
            min_w (float): Ignore contours if the bbox width is less than this value.
            min_h (float): Ignore contours if the bbox height is less than this value.
            clip_image_res_ratio (float, optional): Resolution ratio of clipped bitmap.
                Defaults to 3.0.

        Returns:
            tuple: (list of shape raw dict, list of image raw dict).
        '''
        ie = ImagesExtractor(self.parent.page_engine, image_settings)
        with ie.reuse_clips():
            return self._convert_paths(ie, min_svg_gap_dx, min_svg_gap_dy, min_w, min_h, clip_image_res_ratio)

    def _convert_paths(self, ie, min_svg_gap_dx, min_svg_gap_dy, min_w, min_h, clip_image_res_ratio):
        iso_shapes, images = [], []

        def clip(rect):
            # The pixel contours and paths are in displayed coordinates.
            # The image extractor accepts original page coordinates so the
            # block can follow the same rotation step as text and bitmaps.
            page = self.parent.page_engine
            if page.rotation:
                rect = rect * page.derotation_matrix
            return ie.clip_page_to_dict(rect, rm_image=True, clip_image_res_ratio=clip_image_res_ratio)

        def add_shapes(paths):
            # Word table borders cannot represent a line in the whitespace
            # between two boxes. Keep just the line in page coordinates.
            if not self.parent.page_engine.rotation:
                lines = list(paths._legend_lines())
                if lines:
                    for line in lines:
                        picture = clip(line.bbox)
                        picture["type"] = BlockType.FLOAT_IMAGE.value
                        images.append(picture)
                    used = set(lines)
                    paths = Paths([p for p in paths if p not in used])
            iso_shapes.extend(paths.to_shapes())

        if self.is_iso_oriented:
            add_shapes(self)
            return iso_shapes, images

        # detect svg with python opencv
        groups = ie.detect_svg_contours(min_svg_gap_dx, min_svg_gap_dy, min_w, min_h)

        # `bbox` is the external bbox of current region, while `inner_bboxes` are the inner contours
        # of level-2 hierarchy, i.e. contours under table cell.
        # * it a table (or text style) if paths contained in `bbox` but excluded from `inner_bboxes`
        #   are all iso-oriented -> export iso-shapes, clip page image based on `inner_bboxes`;
        # * otherwise, it's a vector graphic -> clip page image (without any text) based on `bbox`
        def contained_in_inner_contours(path:Path, contours:list):
            for bbox in contours:
                if fitz.Rect(bbox).contains(path.bbox): return True
            return False

        # group every path to one of the detected bbox
        group_paths = [Paths() for _ in groups] # type: list[Paths]
        for path in self._instances:
            for (bbox, inner_bboxes), paths in zip(groups, group_paths):
                if path.bbox.intersects(bbox):
                    if not contained_in_inner_contours(path, inner_bboxes): paths.append(path)
                    break

        # check each group
        for (bbox, inner_bboxes), paths in zip(groups, group_paths): 
            # all iso-oriented paths -> it's a table, but might contain svg in cell as well
            upright = paths.is_iso_oriented
            header = None if upright or self.parent.page_engine.rotation else paths._diagonal_header()
            if header is not None and not self.parent.page_engine.rect.contains(header):
                header = None
            if upright or header is not None:
                add_shapes(paths)
                if header is not None:
                    # Anchor only the decoration. Keep text in the original
                    # cell even if the cell contains no overlapping label.
                    picture = clip(header + (1, 1, -1, -1))
                    picture["type"] = BlockType.FLOAT_IMAGE.value
                    images.append(picture)
                    inner_bboxes = [box for box in inner_bboxes if not header.intersects(box)]
                for svg_bbox in inner_bboxes:
                    images.append(clip(fitz.Rect(svg_bbox)))

            # otherwise, it's a svg
            else:
                images.append(clip(fitz.Rect(bbox)))

        return iso_shapes, images
