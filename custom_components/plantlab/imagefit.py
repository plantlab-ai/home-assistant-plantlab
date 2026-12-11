from __future__ import annotations

import io

from homeassistant.exceptions import HomeAssistantError
from PIL import Image, ImageOps, UnidentifiedImageError

FALLBACK_BODY_LIMIT = 32 * 1024 * 1024
MULTIPART_RESERVE = 64 * 1024
_QUALITIES = (90, 85, 80, 75, 70)
_SCALE_STEP = 0.85
_SCALE_FLOOR = 0.2


def share_per_image(count: int, body_limit: int = FALLBACK_BODY_LIMIT) -> int:
    return (body_limit - MULTIPART_RESERVE) // count


def fit_image(data: bytes, filename: str, share: int) -> tuple[bytes, str]:
    """Return the image unchanged when it fits the share, else a smaller JPEG and its new filename."""
    if len(data) <= share:
        return data, filename
    try:
        source = Image.open(io.BytesIO(data))
        source.load()
    except (UnidentifiedImageError, OSError) as err:
        raise HomeAssistantError(f"PlantLab cannot shrink {filename} to fit the request: {err}") from err
    image = ImageOps.exif_transpose(source).convert("RGB")
    stem = filename.rsplit(".", 1)[0] if "." in filename else filename
    scale = 1.0
    while True:
        candidate = image if scale == 1.0 else image.resize((round(image.width * scale), round(image.height * scale)))
        for quality in _QUALITIES if scale == 1.0 else (_QUALITIES[2],):
            out = io.BytesIO()
            candidate.save(out, "JPEG", quality=quality)
            if out.tell() <= share:
                return out.getvalue(), f"{stem}.jpg"
        scale *= _SCALE_STEP
        if scale < _SCALE_FLOOR:
            raise HomeAssistantError(f"PlantLab cannot shrink {filename} below {share} bytes")


def fit_images(images: list[tuple[bytes, str]], body_limit: int = FALLBACK_BODY_LIMIT) -> list[tuple[bytes, str]]:
    share = share_per_image(len(images), body_limit)
    return [fit_image(data, filename, share) for data, filename in images]
