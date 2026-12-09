"""Image validation, EXIF stripping, resizing, and thumbnail generation with Pillow."""

from io import BytesIO
from pathlib import Path
import uuid
from fastapi import HTTPException, UploadFile
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_IMAGE_BYTES = 2 * 1024 * 1024  # 2 MB
MAX_IMAGE_PIXELS = 25_000_000  # Guard against decompression bombs
MAX_DIMENSION_PX = 768
THUMBNAIL_MAX_PX = 256
ALLOWED_CONTENT_TYPES = {
    "image/jpeg": ("JPEG", ".jpg"),
    "image/png": ("PNG", ".png"),
    "image/webp": ("WEBP", ".webp"),
}
ALLOWED_PIL_FORMATS = {"JPEG", "PNG", "WEBP"}

Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS


async def validate_and_sanitize_image(
    upload: UploadFile,
) -> tuple[bytes, str, str]:
    """Validate an uploaded image, strip EXIF, and resize to <=768px.

    Returns (sanitized_bytes, mime_type, file_extension).
    """
    content_type = (upload.content_type or "").lower()
    if content_type not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(
            status_code=400,
            detail="Unsupported image type. Allowed types: JPEG, PNG, WEBP.",
        )

    raw_bytes = await upload.read(MAX_IMAGE_BYTES + 1)
    if len(raw_bytes) == 0:
        raise HTTPException(status_code=400, detail="Uploaded image is empty.")
    if len(raw_bytes) > MAX_IMAGE_BYTES:
        raise HTTPException(
            status_code=413, detail="Image exceeds the 2 MB maximum size limit."
        )

    try:
        with Image.open(BytesIO(raw_bytes)) as img:
            img.verify()
        with Image.open(BytesIO(raw_bytes)) as img:
            if img.format not in ALLOWED_PIL_FORMATS:
                raise HTTPException(
                    status_code=400,
                    detail="Invalid image format. Allowed formats: JPEG, PNG, WEBP.",
                )
            oriented = ImageOps.exif_transpose(img)
            pil_format, ext = ALLOWED_CONTENT_TYPES[content_type]
            if pil_format == "JPEG" and oriented.mode not in ("RGB", "L"):
                oriented = oriented.convert("RGB")
            elif pil_format == "WEBP" and oriented.mode not in ("RGB", "RGBA"):
                oriented = oriented.convert("RGBA")

            oriented.thumbnail((MAX_DIMENSION_PX, MAX_DIMENSION_PX))

            clean_img = Image.new(oriented.mode, oriented.size)
            clean_img.paste(oriented)

            out_buf = BytesIO()
            save_kwargs = {"quality": 85} if pil_format in ("JPEG", "WEBP") else {}
            clean_img.save(out_buf, format=pil_format, **save_kwargs)
            sanitized_bytes = out_buf.getvalue()
    except HTTPException:
        raise
    except Image.DecompressionBombError as exc:
        raise HTTPException(
            status_code=400, detail="Image resolution exceeds safe processing limits."
        ) from exc
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise HTTPException(
            status_code=400, detail="Uploaded file is not a valid image."
        ) from exc

    return sanitized_bytes, content_type, ext


async def process_and_save_image(
    upload: UploadFile, upload_dir: str
) -> tuple[bytes, str, str]:
    """Validate, sanitize, and save an uploaded image to upload_dir."""
    sanitized_bytes, content_type, ext = await validate_and_sanitize_image(upload)
    Path(upload_dir).mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex}{ext}"
    dest = Path(upload_dir) / filename
    dest.write_bytes(sanitized_bytes)
    return sanitized_bytes, content_type, filename


def make_thumbnail_bytes(
    upload_dir: str, filename: str | None, max_px: int = THUMBNAIL_MAX_PX
) -> tuple[bytes, str] | None:
    """Create a small JPEG thumbnail (<=256px) for capped AI image comparison."""
    if not filename:
        return None
    file_path = Path(upload_dir) / filename
    if not file_path.is_file():
        return None
    try:
        with Image.open(file_path) as img:
            thumb = img.convert("RGB")
            thumb.thumbnail((max_px, max_px))
            buf = BytesIO()
            thumb.save(buf, format="JPEG", quality=75)
            return buf.getvalue(), "image/jpeg"
    except (Image.DecompressionBombError, UnidentifiedImageError, OSError, ValueError):
        return None
