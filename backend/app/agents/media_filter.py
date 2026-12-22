"""Helpers for filtering user media and preparing in-memory VLM thumbnails without touching originals."""

import base64
import io
from pathlib import Path

OS_AND_APP_ASSET_MARKERS = (
    "/system/",
    "/vendor/",
    "/networkresource/",
    "/drawable",
    "/mipmap",
    "/framework/",
    "/apex/",
    "/priv-app/",
    "/product/media/",
)


def is_investigative_user_media(file_reference: str | None) -> bool:
    """Return True if file_reference points to an exported file and is not an OS/app UI asset."""
    if not file_reference:
        return False
    lower = file_reference.replace("\\", "/").lower()
    if any(marker in lower for marker in OS_AND_APP_ASSET_MARKERS):
        return False
    return True


def encode_image_for_vlm(file_path: Path, max_dim: int = 1024) -> str:
    """Downscale an in-memory copy to max_dim for faster VLM inference without modifying the original."""
    try:
        from PIL import Image

        with Image.open(file_path) as img:
            if max(img.size) > max_dim:
                copy = img.copy()
                copy.thumbnail((max_dim, max_dim))
                buf = io.BytesIO()
                copy.convert("RGB").save(buf, format="JPEG", quality=85)
                return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        pass
    return base64.b64encode(file_path.read_bytes()).decode("ascii")
