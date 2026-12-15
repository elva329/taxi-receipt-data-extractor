"""Image preprocessing utilities for faded, stamped, or rotated taxi receipts."""

from __future__ import annotations

import base64
import io
from dataclasses import dataclass
from typing import Optional

from PIL import Image, ImageEnhance, ImageFilter, ImageOps


@dataclass
class PreparedReceiptImages:
    """Prepared image variants for display, Vision LLM input, and OCR."""

    display_image: Image.Image
    ocr_variants: list[tuple[str, Image.Image]]
    ocr_extra_variants: list[tuple[str, Image.Image]]
    jpeg_bytes_for_vlm: bytes


def load_image_safely(image_bytes: bytes, rotation_degrees: int = 0) -> Image.Image:
    """Load raw bytes into an EXIF-corrected RGB PIL Image, optionally rotated clockwise."""
    with Image.open(io.BytesIO(image_bytes)) as img:
        corrected = ImageOps.exif_transpose(img)
        rgb = corrected.convert("RGB")
    if rotation_degrees % 360 != 0:
        # PIL rotate() is counter-clockwise, so negate for intuitive clockwise degrees.
        rgb = rgb.rotate(-(rotation_degrees % 360), expand=True)
    return rgb


def _upscale_for_ocr(image: Image.Image, min_short_side: int = 900, max_long_side: int = 2200) -> Image.Image:
    """Upscale low-resolution receipt images so small thermal text stays crisp for OCR."""
    width, height = image.size
    short_side = min(width, height)
    long_side = max(width, height)
    if short_side >= min_short_side or long_side >= max_long_side or short_side <= 0:
        return image
    scale = min(min_short_side / float(short_side), max_long_side / float(long_side), 2.5)
    if scale <= 1.05:
        return image
    new_size = (max(1, int(width * scale)), max(1, int(height * scale)))
    return image.resize(new_size, Image.Resampling.LANCZOS)


def suppress_red_stamp(image: Image.Image) -> Image.Image:
    """
    Extract and enhance the red channel to suppress red ink stamps.

    Red invoice/company stamps reflect red light heavily, so in the red channel
    the stamp becomes light/faint while dark black or blue thermal ink remains dark.
    """
    red_channel, _, _ = image.split()
    contrasted = ImageOps.autocontrast(red_channel, cutoff=0.5)
    sharpened = contrasted.filter(ImageFilter.SHARPEN)
    return sharpened.convert("RGB")


def enhance_faded_receipt(image: Image.Image) -> Image.Image:
    """Boost local contrast and sharpness for faded thermal receipt ink."""
    gray = ImageOps.grayscale(image)
    contrasted = ImageOps.autocontrast(gray, cutoff=1)
    boosted = ImageEnhance.Contrast(contrasted).enhance(1.35)
    sharpened = boosted.filter(ImageFilter.SHARPEN)
    return sharpened.convert("RGB")


def _apply_clahe(image: Image.Image, clip_limit: float) -> Image.Image:
    """Apply CLAHE to recover very faint thermal print; fall back to autocontrast."""
    try:
        import cv2
        import numpy as np

        gray = np.array(ImageOps.grayscale(image))
        enhanced = cv2.createCLAHE(
            clipLimit=clip_limit, tileGridSize=(8, 8)).apply(gray)
        return Image.fromarray(enhanced).convert("RGB")
    except Exception:
        return ImageOps.autocontrast(ImageOps.grayscale(image), cutoff=1).convert("RGB")


def enhance_faded_receipt_clahe(image: Image.Image) -> Image.Image:
    """Stronger local-contrast enhancement for receipts with nearly invisible ink."""
    return _apply_clahe(image, clip_limit=4.0)


def suppress_red_stamp_clahe(image: Image.Image) -> Image.Image:
    """Red-channel view with local contrast, to read print hidden under red stamps."""
    red_channel = image.split()[0]
    try:
        import cv2
        import numpy as np

        enhanced = cv2.createCLAHE(
            clipLimit=4.0, tileGridSize=(8, 8)).apply(np.array(red_channel))
        return Image.fromarray(enhanced).convert("RGB")
    except Exception:
        contrasted = ImageOps.autocontrast(red_channel, cutoff=0.5)
        return contrasted.convert("RGB")


def encode_image_for_vlm(image: Image.Image, max_side: int = 1800) -> bytes:
    """Resize oversized images smoothly and encode as high-quality JPEG bytes."""
    working = image.copy()
    width, height = working.size
    longest = max(width, height)
    if longest > max_side:
        scale = max_side / float(longest)
        new_size = (max(1, int(width * scale)), max(1, int(height * scale)))
        working = working.resize(new_size, Image.Resampling.LANCZOS)

    buf = io.BytesIO()
    working.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def encode_bytes_to_base64(data: bytes) -> str:
    """Return base64 ASCII string for API payloads."""
    return base64.b64encode(data).decode("ascii")


def prepare_receipt_images(
    image_bytes: bytes,
    rotation_degrees: int = 0,
    max_vlm_side: Optional[int] = 1800,
) -> PreparedReceiptImages:
    """Build normalized display, VLM JPEG, and OCR-enhanced image variants."""
    display_img = load_image_safely(image_bytes, rotation_degrees=rotation_degrees)
    vlm_bytes = encode_image_for_vlm(display_img, max_side=max_vlm_side or 1800)
    ocr_base = _upscale_for_ocr(display_img)

    ocr_variants = [
        ("original", ocr_base),
        ("red_stamp_suppressed", suppress_red_stamp(ocr_base)),
        ("faded_enhanced", enhance_faded_receipt(ocr_base)),
    ]
    # Stronger variants are only OCR'd when the fast pass misses fields.
    ocr_extra_variants = [
        ("clahe_enhanced", enhance_faded_receipt_clahe(ocr_base)),
        ("red_channel_clahe", suppress_red_stamp_clahe(ocr_base)),
    ]
    return PreparedReceiptImages(
        display_image=display_img,
        ocr_variants=ocr_variants,
        ocr_extra_variants=ocr_extra_variants,
        jpeg_bytes_for_vlm=vlm_bytes,
    )
