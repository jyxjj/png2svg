from __future__ import annotations

import base64
import io
from dataclasses import dataclass

from PIL import Image, ImageEnhance, ImageFilter, ImageOps, ImageStat


MAX_SIDE = 1600


@dataclass
class PreparedImage:
    width: int
    height: int
    original_bytes: bytes
    original_mime: str
    enhanced_bytes: bytes
    enhanced_mime: str
    preview_original: str
    preview_enhanced: str


def _to_rgb(image: Image.Image) -> Image.Image:
    image = ImageOps.exif_transpose(image)
    if image.mode in ("RGBA", "LA"):
        background = Image.new("RGB", image.size, (255, 255, 255))
        background.paste(image, mask=image.split()[-1])
        return background
    return image.convert("RGB")


def _resize(image: Image.Image) -> Image.Image:
    width, height = image.size
    longest = max(width, height)
    if longest <= MAX_SIDE:
        return image
    scale = MAX_SIDE / longest
    new_size = (max(1, int(width * scale)), max(1, int(height * scale)))
    return image.resize(new_size, Image.Resampling.LANCZOS)


def _encode_jpeg(image: Image.Image, quality: int = 90) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=quality, optimize=True)
    return buffer.getvalue()


def _data_url(payload: bytes, mime: str) -> str:
    encoded = base64.b64encode(payload).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def enhance_for_features(image: Image.Image) -> Image.Image:
    """Boost local contrast so holes and dark marks stand out.

    This view is only an auxiliary cue for the vision model. White rods on
    foam often disappear here, which is why the original photo is always sent.
    """
    gray = ImageOps.grayscale(image)
    gray = ImageOps.autocontrast(gray, cutoff=1)
    gray = ImageEnhance.Contrast(gray).enhance(1.8)
    gray = gray.filter(ImageFilter.UnsharpMask(radius=2, percent=160, threshold=2))

    stats = ImageStat.Stat(gray)
    mean = stats.mean[0]
    # Keep a light background so dark holes remain visible as dark marks.
    if mean < 90:
        gray = ImageOps.invert(gray)
        gray = ImageOps.autocontrast(gray, cutoff=1)

    return ImageOps.colorize(gray, black="#111111", white="#f4f1ea")


def prepare_image(raw: bytes) -> PreparedImage:
    image = _resize(_to_rgb(Image.open(io.BytesIO(raw))))
    original_bytes = _encode_jpeg(image, quality=92)
    enhanced = enhance_for_features(image)
    enhanced_bytes = _encode_jpeg(enhanced, quality=90)
    width, height = image.size
    return PreparedImage(
        width=width,
        height=height,
        original_bytes=original_bytes,
        original_mime="image/jpeg",
        enhanced_bytes=enhanced_bytes,
        enhanced_mime="image/jpeg",
        preview_original=_data_url(original_bytes, "image/jpeg"),
        preview_enhanced=_data_url(enhanced_bytes, "image/jpeg"),
    )


def bytes_to_data_url(payload: bytes, mime: str) -> str:
    return _data_url(payload, mime)
