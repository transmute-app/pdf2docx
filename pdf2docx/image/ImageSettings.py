"""Options for preserving and encoding pictures in Word documents."""

# Adapted from RainLib's ArtifexSoftware/pdf2docx#380 (MIT).

from dataclasses import dataclass
from io import BytesIO
import math

from PIL import Image


@dataclass(frozen=True)
class ImageSettings:
    image_format: str = "preserve"
    image_jpeg_quality: int = 95
    image_max_dpi: float = 0
    image_png_compress_level: int = 6

    def __post_init__(self):
        if self.image_format not in ("preserve", "jpeg", "png"):
            raise ValueError("image_format must be preserve, jpeg or png")
        if (
            isinstance(self.image_jpeg_quality, bool)
            or not isinstance(self.image_jpeg_quality, int)
            or not 1 <= self.image_jpeg_quality <= 100
        ):
            raise ValueError("image_jpeg_quality must be an integer within 1..100")
        if (
            type(self.image_max_dpi) not in (int, float)
            or not math.isfinite(self.image_max_dpi)
            or self.image_max_dpi < 0
        ):
            raise ValueError(
                "image_max_dpi must be finite and >= 0 (0 keeps native pixels)"
            )
        if (
            isinstance(self.image_png_compress_level, bool)
            or not isinstance(self.image_png_compress_level, int)
            or not 0 <= self.image_png_compress_level <= 9
        ):
            raise ValueError("image_png_compress_level must be an integer within 0..9")

    @classmethod
    def from_settings(cls, settings):
        # Standalone image helpers may also receive an unvalidated mapping.
        if "_image_settings" in settings:
            return settings["_image_settings"]
        return cls(
            **{
                key: settings[key]
                for key in cls.__dataclass_fields__
                if key in settings
            }
        )

    def apply(self, raw, rotation=0, display_bbox=None):
        """Preserve supported bytes by default; re-encode only for a requested change.

        Alpha is never flattened just to satisfy a JPEG request. Unsupported PDF
        encodings and composited images use PNG because Word cannot embed them.
        """
        if (
            self.image_format == "preserve"
            and not self.image_max_dpi
            and rotation % 90 == 0
        ):
            return {**raw, "rotation": (-rotation) % 360}
        with Image.open(BytesIO(raw["image"])) as original:
            source_format = original.format
            target_format = {"jpeg": "JPEG", "png": "PNG"}.get(
                self.image_format, source_format
            )
            if target_format not in ("JPEG", "PNG", "BMP", "GIF", "TIFF"):
                target_format = "PNG"
            has_alpha = "A" in original.getbands() or "transparency" in original.info
            if has_alpha and target_format == "JPEG":
                target_format = "PNG"
            bbox = display_bbox or raw["bbox"]
            width_pt = abs(bbox[2] - bbox[0])
            height_pt = abs(bbox[3] - bbox[1])
            rotated_size = (
                (original.height, original.width) if rotation % 180 else original.size
            )
            scale = 1.0
            if self.image_max_dpi and width_pt and height_pt:
                scale = min(
                    1.0,
                    width_pt * self.image_max_dpi / (72 * rotated_size[0]),
                    height_pt * self.image_max_dpi / (72 * rotated_size[1]),
                )
            retain_encoding = self.image_format == "preserve" or (
                self.image_format == "jpeg" and self.image_jpeg_quality == 100
            )
            if (
                scale == 1.0
                and target_format == source_format
                and retain_encoding
                and rotation % 90 == 0
            ):
                # Rotate the DrawingML picture, not its compressed pixels. This also
                # preserves JPEGs whose dimensions are not MCU-aligned for jpegtran.
                return {**raw, "rotation": (-rotation) % 360}
            image = original
            if raw.get("flip_v"):
                image = image.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
            if rotation % 360:
                image = image.rotate(rotation, expand=True)
            if image.mode == "P" and has_alpha and scale < 1.0:
                image = image.convert("RGBA")
            if scale < 1.0:
                image = image.resize(
                    (
                        max(1, round(image.width * scale)),
                        max(1, round(image.height * scale)),
                    ),
                    Image.Resampling.LANCZOS,
                )
            if target_format == "JPEG" and image.mode not in ("RGB", "L"):
                image = image.convert("RGB")
            output = BytesIO()
            options = (
                {
                    "quality": self.image_jpeg_quality,
                    "optimize": self.image_jpeg_quality < 100,
                }
                if target_format == "JPEG"
                else {}
            )
            if target_format == "JPEG" and self.image_jpeg_quality == 100:
                # Pillow's optimized encoder underestimates its buffer for dense 4:4:4
                # images at quality 100. Streaming encoding keeps the same quality.
                options["subsampling"] = 0
            if target_format == "PNG":
                options["compress_level"] = self.image_png_compress_level
            image.save(output, format=target_format, **options)
            return {
                **raw,
                "image": output.getvalue(),
                "width": image.width,
                "height": image.height,
                "rotation": 0,
                "flip_v": False,
            }
