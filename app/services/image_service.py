"""Upload validation, EXIF stripping, compression, and ID-card Gaussian blur."""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL import Image as PILImage

ALLOWED_IMAGE_TYPES: dict[str, str] = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
}


class ImageValidationError(ValueError):
    """Raised when an uploaded image fails size, magic-byte, or decoding checks."""


@dataclass(frozen=True)
class ProcessedImage:
    """Sanitized image output ready for private/public storage."""

    sanitized_bytes: bytes
    blurred_bytes: bytes
    content_type: str
    width: int
    height: int


def detect_magic_image_type(raw: bytes) -> str | None:
    """Identify image type solely from magic bytes (never trust file extensions)."""
    if len(raw) < 12:
        return None
    if raw.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "WEBP"
    return None


def _save_clean_image(image: PILImage.Image, fmt: str, max_dim: int) -> tuple[bytes, int, int]:
    """Resize if needed and re-encode without EXIF/GPS metadata."""
    from PIL import Image

    copy = image.copy()
    copy.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)

    if fmt == "JPEG":
        if copy.mode not in ("RGB", "L"):
            copy = copy.convert("RGB")
        buf = BytesIO()
        copy.save(buf, format="JPEG", quality=84, optimize=True)
        return buf.getvalue(), copy.width, copy.height

    if fmt == "WEBP":
        if copy.mode not in ("RGB", "RGBA"):
            copy = copy.convert("RGB")
        buf = BytesIO()
        copy.save(buf, format="WEBP", quality=82, method=4)
        return buf.getvalue(), copy.width, copy.height

    # PNG
    if copy.mode not in ("RGB", "RGBA", "L"):
        copy = copy.convert("RGBA")
    buf = BytesIO()
    copy.save(buf, format="PNG", optimize=True)
    return buf.getvalue(), copy.width, copy.height


def process_uploaded_image(raw: bytes, max_bytes: int = 5 * 1024 * 1024) -> ProcessedImage:
    """Validate magic bytes & size, strip EXIF, resize, and build blurred thumbnail."""
    if not raw:
        raise ImageValidationError("Uploaded image file is empty.")
    if len(raw) > max_bytes:
        raise ImageValidationError("Image exceeds the 5 MB upload limit.")

    detected_fmt = detect_magic_image_type(raw)
    if detected_fmt is None or detected_fmt not in ALLOWED_IMAGE_TYPES:
        raise ImageValidationError("Only JPEG, PNG, and WebP images are permitted.")

    from PIL import Image, ImageFilter, ImageOps, UnidentifiedImageError

    try:
        with Image.open(BytesIO(raw)) as img:
            img.load()
            if img.format not in ALLOWED_IMAGE_TYPES or img.format != detected_fmt:
                raise ImageValidationError("Image header does not match valid JPEG/PNG/WebP data.")
            oriented = ImageOps.exif_transpose(img)
            # Reconstruct a fresh pixel buffer so all EXIF/XMP/GPS chunks are stripped.
            clean_img = Image.new(oriented.mode, oriented.size)
            clean_img.paste(oriented)
    except ImageValidationError:
        raise
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ImageValidationError("Corrupted or unreadable image file.") from exc

    sanitized_bytes, width, height = _save_clean_image(clean_img, detected_fmt, max_dim=1280)
    blurred_img = clean_img.copy()
    blurred_img.thumbnail((640, 640), Image.Resampling.LANCZOS)
    blurred_img = blurred_img.filter(ImageFilter.GaussianBlur(radius=18))
    blurred_bytes, _, _ = _save_clean_image(blurred_img, detected_fmt, max_dim=640)

    return ProcessedImage(
        sanitized_bytes=sanitized_bytes,
        blurred_bytes=blurred_bytes,
        content_type=ALLOWED_IMAGE_TYPES[detected_fmt],
        width=width,
        height=height,
    )
