"""Extract images from PDF.

Both raster images and vector graphics are considered:

* Normal images like jpeg or png could be extracted with method ``page.get_text('rawdict')``
  and ``Page.get_images()``. Note the process for png images with alpha channel.
* Vector graphics are actually composed of a group of paths, represented by operators like
  ``re``, ``m``, ``l`` and ``c``. They're detected by finding the contours with ``opencv``.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from contextlib import ExitStack, contextmanager
import math
from io import BytesIO
import pymupdf as fitz
from PIL import Image
from .ContentStream import form_paints, has_inline_image, hide_paint, painted_resources
from .ImageSettings import ImageSettings
from .MrcLayers import extract_mrc_layers
from .TaggedImages import image_descriptions
from ..common.Collection import Collection
from ..common.share import BlockType, rect_coords
from ..common.algorithm import recursive_xy_cut, inner_contours, xy_project_profile


@dataclass(frozen=True)
class _Placement:
    """One image paint, from either a resource or a text-page image block."""

    bbox: fitz.Rect
    width: int
    height: int
    rotation: int
    flip_v: bool
    resource: tuple | None = None
    block: dict | None = None


class ImagesExtractor:
    """Extract images from PDF."""

    def __init__(self, page: fitz.Page, image_settings=None) -> None:
        """Extract images from PDF page.

        Args:
            page (fitz.Page): pdf page to extract images.
        """
        self._page = page
        self._image_settings = image_settings or ImageSettings()
        self._display_lists: dict[bool, fitz.DisplayList] | None = None

    @contextmanager
    def reuse_clips(self):
        """Reuse the filtered drawing instructions during one extraction pass.

        The source streams are restored before the first crop is rendered.
        Discard the lists when the pass ends so later page edits are visible.
        """
        previous = self._display_lists
        self._display_lists = {}
        try:
            yield
        finally:
            self._display_lists = previous

    def clip_page_to_pixmap(
        self, bbox: fitz.Rect | None = None, rm_image: bool = False, zoom: float = 3.0
    ):
        """Clip page pixmap according to ``bbox``.

        Args:
            bbox (fitz.Rect, optional): Target area to clip. Defaults to None, i.e. entire page.
                Note that ``bbox`` depends on un-rotated page CS, while clipping page is based on
                the final page.
            rm_image (bool): remove images or not.
            zoom (float, optional): Improve resolution by this rate. Defaults to 3.0.

        Returns:
            fitz.Pixmap: The extracted pixmap.
        """
        if bbox is None:
            clip_bbox = self._page.rect

        # transform to the final bbox when page is rotated
        elif self._page.rotation:
            clip_bbox = bbox * self._page.rotation_matrix

        else:
            clip_bbox = bbox

        clip_bbox = self._page.rect & clip_bbox

        # improve resolution
        # - https://pymupdf.readthedocs.io/en/latest/faq.html#how-to-increase-image-resolution
        # - https://github.com/pymupdf/PyMuPDF/issues/181
        matrix = fitz.Matrix(zoom, zoom)
        if self._display_lists is not None:
            # Bitmap composites retain images. Vector contours and clips must
            # omit them. Neither list includes the editable text layer.
            if rm_image not in self._display_lists:
                with self._hide_page_text_and_images(self._page, rm_text=True, rm_image=rm_image):
                    self._display_lists[rm_image] = self._page.get_displaylist()
            return self._display_lists[rm_image].get_pixmap(clip=clip_bbox, matrix=matrix)
        with self._hide_page_text_and_images(
            self._page, rm_text=True, rm_image=rm_image
        ):
            return self._page.get_pixmap(clip=clip_bbox, matrix=matrix)

    def clip_page_to_dict(
        self,
        bbox: fitz.Rect | None = None,
        rm_image: bool = False,
        clip_image_res_ratio: float = 3.0,
        *, keep_text: bool = False,
    ):
        """Clip page pixmap according to ``bbox`` and convert to source image.

        Args:
            bbox (fitz.Rect, optional): Target area to clip. Defaults to None, i.e. entire page.
            rm_image (bool): remove images or not.
            clip_image_res_ratio (float, optional): Resolution ratio of clipped bitmap.
                Defaults to 3.0.
            keep_text (bool): Render the complete region with its labels.

        Returns:
            dict: An image block with its source coordinates.
        """
        # MuPDF clips rendered pixels to the page. Use the same visible
        # area for placement or the bitmap is stretched back over the
        # off-page part of the original drawing.
        bounds = self._page.rect * self._page.derotation_matrix
        source_bbox = bounds if bbox is None else bounds & bbox
        if source_bbox.is_empty:
            raise ValueError("The image clip must intersect the page")
        display_bbox = rect_coords(source_bbox * self._page.rotation_matrix)
        if keep_text:
            ratio = clip_image_res_ratio
            if self._image_settings.image_max_dpi:
                ratio = min(ratio, self._image_settings.image_max_dpi / 72)
            pix = self._page.get_pixmap(clip=fitz.Rect(display_bbox), matrix=fitz.Matrix(ratio, ratio))
        else:
            pix = self.clip_page_to_pixmap(bbox=source_bbox, rm_image=rm_image, zoom=clip_image_res_ratio)
        return self._image_settings.apply(
            self._to_raw_dict(pix, source_bbox), display_bbox=display_bbox
        )

    @staticmethod
    def _get_image_rotation(matrix) -> int:
        """Extract rotation angle (0, 90, 180, 270) from image transform matrix.

        Handles 90-degree multiples only. Based on PyMuPDF Matrix format:
        fitz.Matrix(90) -> (0, 1, -1, 0, ...), Matrix(180) -> (-1, 0, 0, -1, ...).
        """
        if matrix is None:
            return 0
        try:
            a, b = matrix.a, matrix.b
        except AttributeError:
            return 0
        # Round to nearest 90 degrees using atan2
        angle_rad = math.atan2(b, a)
        angle_deg = round(math.degrees(angle_rad) / 90) * 90
        return int(angle_deg % 360)

    def _mask_size(self, paint):
        """Read soft-mask dimensions without decoding the opacity plane."""
        if paint.resource and paint.resource[1]:
            doc, xref = self._page.parent, paint.resource[1]
            width_type, width = doc.xref_get_key(xref, "Width")
            height_type, height = doc.xref_get_key(xref, "Height")
            if width_type == height_type == "int" and int(width) > 0 and int(height) > 0:
                return int(width), int(height)
            # Keep MuPDF's recovery for incomplete image dictionaries.
            mask = fitz.Pixmap(doc, xref)
            return mask.width, mask.height
        if paint.block and paint.block.get("mask"):
            with Image.open(BytesIO(paint.block["mask"])) as mask:
                return mask.size
        return 0, 0

    # Native image handling adapted from RainLib's ArtifexSoftware/pdf2docx#380 (MIT).
    def _bitmap_clip_ratio(self, group, bbox, fallback):
        """Composite at native bitmap density, not an arbitrary high/low DPI.

        Bound the canvas to the input pixel budget when overlapping images have
        very different densities. Vector-only regions still use the clip setting.
        """
        ratios, pixel_budget = [], 0
        for paint in group:
            rect = paint.bbox
            width, height = paint.width, paint.height
            # Repeated solid color tiles can have distinct, detailed
            # masks. A composite must retain the painted lettering too.
            mask_width, mask_height = self._mask_size(paint)
            if mask_width * mask_height > width * height:
                width, height = mask_width, mask_height
            pixel_budget += width * height
            if paint.rotation % 180:
                width, height = height, width
            if rect.width > 0 and rect.height > 0:
                ratios.append(max(width / rect.width, height / rect.height))
        ratio = max(ratios, default=fallback)
        if bbox.get_area() > 0 and pixel_budget > 0:
            ratio = min(ratio, math.sqrt(pixel_budget / bbox.get_area()))
        if self._image_settings.image_max_dpi:
            ratio = min(ratio, self._image_settings.image_max_dpi / 72)
        return ratio

    def _image_occurrences(self, item, single_resource=False):
        """Find placement without decoding a single-image page for pixel hashes.

        PyMuPDF's get_image_rects builds Pixmaps to match MD5 digests, even
        when the encoded image will be preserved. For the unambiguous case,
        exclude other image sources, check its dimensions against metadata
        and keep the placement transform.
        Repeated images, inline images and complex forms use the complete
        lookup, once per resource instead of twice.
        """
        if single_resource and item[-1] == 0:
            try:
                infos = self._page.get_image_info(hashes=False, xrefs=False)
                if (
                    len(infos) == 1
                    and infos[0]["width"] == item[2]
                    and infos[0]["height"] == item[3]
                ):
                    bbox = fitz.Rect(infos[0]["bbox"])
                    if not bbox.is_empty and not bbox.is_infinite:
                        return [(bbox, fitz.Matrix(infos[0]["transform"]))]
            except (TypeError, AttributeError, ValueError):
                pass
        try:
            return self._page.get_image_rects(item, transform=True)
        except (TypeError, AttributeError):
            return [(bbox, None) for bbox in self._page.get_image_rects(item)]

    def _direct_occurrences(self, items):
        """Pair each direct image name with the matching placement metadata.

        Pixel hashes ignore soft masks, so two distinct pictures may otherwise
        be assigned every occurrence of the same flat color plane. Only use
        content order if every paint and its dimensions can be accounted for.
        """
        try:
            names = painted_resources(self._page.read_contents())
            if not names:
                return None
            resources = {item[7].encode(): item for item in items if item[-1] == 0}
            infos = self._page.get_image_info(hashes=False, xrefs=False)
            if len(names) != len(infos):
                return None
            occurrences: dict[int, list[tuple[fitz.Rect, fitz.Matrix]]] = {item[0]: [] for item in items}
            for name, info in zip(names, infos):
                item = resources.get(name)
                if not item or item[2:4] != (info["width"], info["height"]):
                    return None
                occurrences[item[0]].append((fitz.Rect(info["bbox"]), fitz.Matrix(info["transform"])))
            return occurrences
        except (TypeError, AttributeError, KeyError, ValueError):
            return None

    def _form_occurrences(self, resources, items):
        """Resolve a form's visible images without decoding pixels for hashes."""
        try:
            infos = self._page.get_image_info(hashes=False, xrefs=False)
            sizes = {item[2:4]: xref for xref, item in resources.items()}
            if len(sizes) == len(resources):
                # Placement metadata omits paints clipped out of view.
                order = [sizes.get((info["width"], info["height"])) for info in infos]
            else:
                order = form_paints(self._page, items, len(infos))
            if order is None or len(order) != len(infos):
                return None
            positions: dict[int, list[tuple[fitz.Rect, fitz.Matrix]]] = {xref: [] for xref in resources}
            for xref, info in zip(order, infos):
                if not xref or resources[xref][2:4] != (info["width"], info["height"]):
                    return None
                positions[xref].append((fitz.Rect(info["bbox"]), fitz.Matrix(info["transform"])))
            return positions
        except (TypeError, AttributeError, KeyError, ValueError, RuntimeError, fitz.mupdf.FzErrorBase):
            return None

    def _unambiguous_resource_page(self, *, allow_forms=False):
        """Exclude other image sources before using metadata without xref hashes."""
        try:
            forms = self._page.get_xobjects()
            if (
                (forms and not allow_forms)
                or self._page.first_annot is not None
                or self._page.first_widget is not None
                or has_inline_image(self._page.read_contents())
            ):
                return False
            # Patterns can contain images outside the page's XObject list.
            # Also check inherited resource dictionaries on the page tree.
            doc, xref, visited = self._page.parent, self._page.xref, set()
            if forms:
                if any(font[2] == "Type3" for font in self._page.get_fonts()):
                    return False
                for form in {entry[0] for entry in forms}:
                    if (doc.xref_get_key(form, "Resources/Pattern")[0] != "null"
                            or has_inline_image(doc.xref_stream(form) or b"")):
                        return False
            while xref and xref not in visited:
                visited.add(xref)
                if doc.xref_get_key(xref, "Resources/Pattern")[0] != "null":
                    return False
                kind, parent = doc.xref_get_key(xref, "Parent")
                if kind != "xref":
                    return True
                xref = int(parent.split()[0])
            return False
        except (TypeError, AttributeError, ValueError, RuntimeError, fitz.mupdf.FzErrorBase):
            return False

    def _restore_bilevel_png_depth(self, raw, bits_per_component):
        """Keep PDF binary scans binary after MuPDF's PNG extraction.

        JBIG2 and CCITT cannot keep their PDF streams in a PNG. MuPDF expands
        these scans to eight-bit gray/RGB even though there are only two colors.
        Packing those same samples into one-bit PNG is lossless and keeps
        dimensions unchanged. Never quantize a gray or transparent image.
        """
        if bits_per_component != 1 or self._image_settings.image_format == "jpeg":
            return raw
        with Image.open(BytesIO(raw["image"])) as image:
            if image.format != "PNG" or "transparency" in image.info:
                return raw
            if image.mode == "L" and not any(image.histogram()[1:255]):
                binary = image.convert("1", dither=Image.Dither.NONE)
            elif image.mode == "RGB" and image.getcolors(maxcolors=2) is not None:
                binary = image.quantize(
                    colors=2, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE
                )
                if binary.convert("RGB").tobytes() != image.tobytes():
                    return raw
            else:
                return raw
            output = BytesIO()
            binary.save(
                output,
                "PNG",
                bits=1,
                compress_level=self._image_settings.image_png_compress_level,
            )
        data = output.getvalue()
        return {**raw, "image": data} if len(data) < len(raw["image"]) else raw

    def _soft_mask_is_opaque(self, item):
        """An all-255, same-size soft mask does not change the source pixels.

        Some scanners attach these masks to every JPEG. Decode only the mask
        before deciding whether to retain the compressed JPEG; real transparency
        still requires the existing composition path.
        """
        mask = fitz.Pixmap(self._page.parent, item[1])
        if mask.n != 1 or (mask.width, mask.height) != (item[2], item[3]):
            return False
        # A copy of a full scan can cost tens of megabytes. Keep the mask
        # alive while reducing the borrowed buffer to a single value.
        import numpy as np

        samples = np.frombuffer(mask.samples_mv, dtype=np.uint8)
        if not samples.size or samples.size != mask.width * mask.height:
            return False
        return bool(np.min(samples) == 255)

    def _unlisted_blocks(self, placements):
        """Recover inline images and widget appearances missing from get_images.

        Compare lightweight placement metadata first. Materialize the image
        blocks only if a paint is missing. Include repeated paints at identical
        bounds, which must be composited in page order.
        """

        def key(box, width, height):
            return tuple(box), width, height

        known = Counter(key(p.bbox, p.width, p.height) for p in placements)
        missing = (
            Counter(
                key(info["bbox"], info["width"], info["height"])
                for info in self._page.get_image_info(hashes=False, xrefs=False)
            )
            - known
        )
        if not missing:
            return
        blocks = self._page.get_text("dict", flags=fitz.TEXT_PRESERVE_IMAGES)["blocks"]
        for block in blocks:
            if block["type"] != BlockType.IMAGE.value:
                continue
            position = key(block["bbox"], block["width"], block["height"])
            if missing[position]:
                missing[position] -= 1
                yield block

    def _placements(self, items):
        placements = Collection()
        bounds = self._page.rect * self._page.derotation_matrix

        def add(bbox, matrix, width, height, *, resource=None, block=None):
            if (
                bbox.is_empty
                or bbox.is_infinite
                or bbox.get_area() <= 4
                or not bounds.intersects(bbox)
            ):
                return
            # A negative determinant reflects the y axis before rotation.
            flip_v = matrix is not None and matrix.a * matrix.d < matrix.b * matrix.c
            placements.append(
                _Placement(
                    bbox,
                    width,
                    height,
                    self._get_image_rotation(matrix),
                    flip_v,
                    resource=resource,
                    block=block,
                )
            )

        # One occurrence lookup covers all names for the same resource.
        resources = {item[0]: item for item in items}
        forms = len(resources) > 1 and any(item[-1] for item in items)
        simple = self._unambiguous_resource_page(allow_forms=forms)
        occurrences = None
        if simple and len(resources) > 1:
            occurrences = self._form_occurrences(resources, items) if forms else self._direct_occurrences(items)
            simple = occurrences is not None
        # Keep the established order for unrelated images and repeated paints.
        for item in resources.values():
            positions = (occurrences[item[0]] if occurrences is not None
                         else self._image_occurrences(item, simple))
            for bbox, matrix in positions:
                add(bbox, matrix, item[2], item[3], resource=item)
        if not simple:
            for block in self._unlisted_blocks(placements):
                add(
                    fitz.Rect(block["bbox"]),
                    fitz.Matrix(block["transform"]),
                    block["width"],
                    block["height"],
                    block=block,
                )
        return placements

    def _block_image(self, block, bbox):
        """Recover opacity from a text-page image, including widget appearances."""
        pix = fitz.Pixmap(block["image"])
        if block.get("mask"):
            mask = fitz.Pixmap(block["mask"])
            if mask.n != 1:
                return None
            pix = self._compose_mask(pix, mask)
        return self._to_raw_dict(pix, bbox)

    def _resource_image(self, item, bbox):
        doc = self._page.parent
        # Masks and CMYK still require composition or color conversion.
        extracted = doc.extract_image(item[0])
        if (
            extracted
            and extracted["ext"] in ("jpeg", "jpg", "png")
            and doc.xref_get_key(item[0], "Mask")[0] == "null"
            and doc.xref_get_key(item[0], "Decode")[0] == "null"
            and extracted["colorspace"] in (1, 3)
            # python-docx only recognizes JPEGs with JFIF or Exif headers.
            and (
                extracted["ext"] == "png"
                or extracted["image"][6:10] in (b"JFIF", b"Exif")
            )
            and (not item[1] or self._soft_mask_is_opaque(item))
        ):
            return {
                "type": BlockType.IMAGE.value,
                "bbox": rect_coords(bbox),
                "width": extracted["width"],
                "height": extracted["height"],
                "image": extracted["image"],
            }
        return self._to_raw_dict(self._recover_pixmap(doc, item), bbox)

    def extract_images(self, clip_image_res_ratio: float = 3.0):
        """Extract placed resources, inline images and widget appearances."""
        with self.reuse_clips():
            return self._extract_images(clip_image_res_ratio)

    def _extract_images(self, clip_image_res_ratio):
        items = self._page.get_images(full=True)
        layers = extract_mrc_layers(self._page, self._image_settings, items)
        if layers is not None:
            return layers

        placements = self._placements(items)
        descriptions = image_descriptions(self._page, items, placements)
        groups = placements.group(lambda a, b: a.bbox.intersects(b.bbox))
        images = []
        for group in groups:
            first = group[0]
            bbox = first.bbox
            raw = None
            if len(group) == 1:
                if first.block is not None:
                    if first.block.get("colorspace"):
                        raw = self._block_image(first.block, bbox)
                        depth = first.block["bpc"]
                elif first.resource[5]:
                    raw = self._resource_image(first.resource, bbox)
                    depth = first.resource[4]

            if raw is None:
                # Stencils need their paint color. Overlapping images need the
                # page composite, including any inline pictures in the group.
                clip = fitz.Rect()
                for paint in group:
                    clip |= paint.bbox
                ratio = self._bitmap_clip_ratio(group, clip, clip_image_res_ratio)
                raw = self.clip_page_to_dict(clip, False, ratio)
            else:
                raw = self._restore_bilevel_png_depth(raw, depth)
                raw["flip_v"] = first.flip_v
                display_bbox = rect_coords(bbox * self._page.rotation_matrix)
                raw = self._image_settings.apply(
                    raw, -(self._page.rotation + first.rotation), display_bbox
                )
            if len(group) == 1 and first.resource and first.resource[0] in descriptions:
                raw["description"] = descriptions[first.resource[0]]
            images.append(raw)
        return images

    def detect_svg_contours(
        self, min_svg_gap_dx: float, min_svg_gap_dy: float, min_w: float, min_h: float
    ):
        """Find contour of potential vector graphics.

        Args:
            min_svg_gap_dx (float): Merge svg if the horizontal gap is less than this value.
            min_svg_gap_dy (float): Merge svg if the vertical gap is less than this value.
            min_w (float): Ignore contours if the bbox width is less than this value.
            min_h (float): Ignore contours if the bbox height is less than this value.

        Returns:
            list: A list of potential svg region: (external_bbox, inner_bboxes:list).
        """
        import cv2 as cv

        # clip page and convert to opencv image
        pixmap = self.clip_page_to_pixmap(rm_image=True, zoom=1.0)
        if not pixmap.width or not pixmap.height:
            return []
        gray = self._pixmap_to_cv_image(pixmap, grayscale=True)
        _, binary = cv.threshold(gray, 253, 255, cv.THRESH_BINARY_INV)

        # external bbox: split images with recursive xy cut
        external_bboxes = recursive_xy_cut(
            binary, min_dx=min_svg_gap_dx, min_dy=min_svg_gap_dy
        )

        # inner contours
        grouped_inner_bboxes = [
            inner_contours(binary, bbox, min_w, min_h) for bbox in external_bboxes
        ]

        # combined external and inner contours
        groups = list(zip(external_bboxes, grouped_inner_bboxes))

        # plot detected images for debug
        debug = False
        if debug:
            src = self._pixmap_to_cv_image(pixmap)
            # plot projection profile for each sub-image
            for i, (x0, y0, x1, y1) in enumerate(external_bboxes):
                arr = xy_project_profile(src[y0:y1, x0:x1, :], binary[y0:y1, x0:x1])
                cv.imshow(f"sub-image-{i}", arr)

            for bbox, inner_bboxes in groups:
                # plot external bbox
                x0, y0, x1, y1 = bbox
                cv.rectangle(src, (x0, y0), (x1, y1), (255, 0, 0), 1)

                # plot inner bbox
                for u0, v0, u1, v1 in inner_bboxes:
                    cv.rectangle(src, (u0, v0), (u1, v1), (0, 0, 255), 1)

            cv.imshow("img", src)
            cv.waitKey(0)

        return groups

    @staticmethod
    def _to_raw_dict(image: fitz.Pixmap, bbox: fitz.Rect | fitz.IRect | Sequence[float]):
        """Store Pixmap ``image`` to raw dict.

        Args:
            image (fitz.Pixmap): Pixmap to store.
            bbox (fitz.Rect): Boundary box the pixmap.

        Returns:
            dict: Raw dict of the pixmap.
        """
        # ICC, indexed and CMYK pixmaps may have the same channel count
        # as a regular PNG but require conversion to a device color space.
        if image.colorspace is None:
            # An isolated mask contains opacity samples, with no color data.
            image = fitz.Pixmap(
                fitz.csGRAY, image.width, image.height, image.samples, False
            )
        elif image.colorspace.name not in ("DeviceGray", "DeviceRGB"):
            image = fitz.Pixmap(fitz.csRGB, image)
        return {
            "type": BlockType.IMAGE.value,
            "bbox": rect_coords(bbox),
            "width": image.width,
            "height": image.height,
            "image": image.tobytes(),
        }

    @staticmethod
    @contextmanager
    def _hide_page_text_and_images(page: fitz.Page, rm_text: bool, rm_image: bool):
        """Temporarily hide text and images, including objects shared by pages."""
        # NOTE: text might exist in both content stream and form object stream
        # - content stream, i.e. direct page content
        # - form object, i.e. contents referenced by this page
        xref_list = [xref for (xref, name, invoker, bbox) in page.get_xobjects()]
        xref_list.extend(page.get_contents())

        images = {item[7].encode() for item in page.get_images(full=True)} if rm_image else set()

        doc = page.parent
        with ExitStack() as restore:
            # A form can be referenced multiple times. Always retain its first
            # stream and unwind even if a subsequent edit or rendering fails.
            for xref in dict.fromkeys(xref_list):
                src = doc.xref_stream(xref)
                if not src:
                    continue
                stream = hide_paint(src, rm_text, images, hide_inline=rm_image)
                if stream != src:
                    restore.callback(doc.update_stream, xref, src)
                    # This copy only lives until the display list is built.
                    # Compressing a large drawing here doubles the deflate work.
                    doc.update_stream(xref, stream, compress=False)
            yield

    @staticmethod
    def _compose_mask(pix, mask):
        """Map soft mask and color samples onto the same painted rectangle."""
        if pix.alpha:
            pix = fitz.Pixmap(pix, 0)
        if (pix.width, pix.height) != (mask.width, mask.height):
            # A tiny solid color can be painted through a page-sized mask.
            # Use the more detailed grid, never the product of unrelated
            # maximum widths and heights from two different aspect ratios.
            if mask.width * mask.height > pix.width * pix.height:
                pix = fitz.Pixmap(pix, mask.width, mask.height)
            else:
                mask = fitz.Pixmap(mask, pix.width, pix.height)
        return fitz.Pixmap(pix, mask)


    @staticmethod
    def _recover_pixmap(doc: fitz.Document, item: list):
        """Restore pixmap with soft mask considered.

        References:

            * https://pymupdf.readthedocs.io/en/latest/document.html#Document.getPageImageList
            * https://pymupdf.readthedocs.io/en/latest/faq.html#how-to-handle-stencil-masks
            * https://github.com/pymupdf/PyMuPDF/issues/670

        Args:
            doc (fitz.Document): pdf document.
            item (list): image instance of ``page.get_images()``.

        Returns:
            fitz.Pixmap: Recovered pixmap with soft mask considered.
        """
        # data structure of `item`:
        # (xref, smask, width, height, bpc, colorspace, ...)
        x = item[0]  # xref of PDF image
        s = item[1]  # xref of its /SMask

        # base image
        pix = fitz.Pixmap(doc, x)

        # reconstruct the alpha channel with the smask if exists
        if s > 0:
            mask = fitz.Pixmap(doc, s)
            pix = ImagesExtractor._compose_mask(pix, mask)

        # we may need to adjust something for CMYK pixmaps here ->
        # recreate pixmap in RGB color space if necessary
        # NOTE: pix.colorspace may be None for images with alpha channel values only
        if "CMYK" in item[5].upper():
            pix = fitz.Pixmap(fitz.csRGB, pix)

        return pix

    @staticmethod
    def _pixmap_to_cv_image(pixmap: fitz.Pixmap, *, grayscale=False):
        """Convert a live RGB page raster to an independent OpenCV array."""
        import cv2 as cv
        import numpy as np

        if pixmap.n == 3 and not pixmap.alpha:
            # Page clips use RGB. Read the borrowed pixels while the pixmap
            # is alive, skipping PNG compression, decoding and a BGR copy.
            rgb = np.ndarray(
                (pixmap.height, pixmap.width, 3), dtype=np.uint8,
                buffer=pixmap.samples_mv, strides=(pixmap.stride, 3, 1),
            )
            return cv.cvtColor(rgb, cv.COLOR_RGB2GRAY if grayscale else cv.COLOR_RGB2BGR)

        # Preserve MuPDF's color and alpha handling for other pixmaps.
        data = np.frombuffer(pixmap.tobytes(), np.uint8)
        bgr = cv.imdecode(data, cv.IMREAD_COLOR)
        if bgr is None:
            raise ValueError("Could not decode page image for contour detection")
        return cv.cvtColor(bgr, cv.COLOR_BGR2GRAY) if grayscale else bgr
