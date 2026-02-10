"""Shared EXIF logic for PIL-based image formats (HEIC, PNG, TIFF)."""

from __future__ import annotations

import os
import tempfile
from datetime import datetime
from pathlib import Path

try:
    import piexif
except ImportError:
    piexif = None  # type: ignore[assignment]

SKIP_REASON_DATE_FIELDS = "EXIF date fields already present"


def _has_date_fields(exif_dict: dict) -> bool:
    """Return True if any date field is present."""
    if piexif is None:
        return False
    return bool(
        exif_dict.get("0th", {}).get(piexif.ImageIFD.DateTime)
        or exif_dict.get("Exif", {}).get(piexif.ExifIFD.DateTimeOriginal)
        or exif_dict.get("Exif", {}).get(piexif.ExifIFD.DateTimeDigitized)
    )


def prepare_pil_exif_update(
    exif_bytes: bytes | None,
    date_time: datetime,
    overwrite_exif: bool,
) -> tuple[dict | None, str | None, bool]:
    """Prepare EXIF dict for PIL-based formats.
    Returns (exif_dict, skip_reason, overwrote).
    If skip_reason is set, exif_dict is None and caller should return (False, skip_reason, False).
    """
    if piexif is None:
        raise ImportError("piexif required. Install with: pip install piexif")

    date_str = date_time.strftime("%Y:%m:%d %H:%M:%S")

    if exif_bytes and not overwrite_exif:
        try:
            exif_dict = piexif.load(exif_bytes)
            if _has_date_fields(exif_dict):
                return (None, SKIP_REASON_DATE_FIELDS, False)
        except Exception as e:
            raise ValueError(
                "Could not merge dates into existing EXIF; existing metadata preserved"
            ) from e
    else:
        exif_dict = {
            "0th": {},
            "Exif": {},
            "GPS": {},
            "1st": {},
            "thumbnail": None,
        }

    exif_dict.setdefault("0th", {})[piexif.ImageIFD.DateTime] = date_str
    exif_dict.setdefault("Exif", {})[piexif.ExifIFD.DateTimeOriginal] = date_str
    exif_dict.setdefault("Exif", {})[piexif.ExifIFD.DateTimeDigitized] = date_str
    overwrote = bool(exif_bytes) and overwrite_exif
    return (exif_dict, None, overwrote)


def safe_replace_pil_image(img, file_path: str, **save_kwargs) -> None:
    """Save PIL image to temp file, then replace original. Cleans up on failure."""
    fd, temp_path = tempfile.mkstemp(suffix=Path(file_path).suffix, dir=Path(file_path).parent)
    try:
        os.close(fd)
        img.save(temp_path, **save_kwargs)
        os.replace(temp_path, file_path)
    except Exception:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise
