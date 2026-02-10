"""HEIC/HEIF image metadata handling using pillow-heif."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

try:
    import piexif
    from PIL import Image
except ImportError as e:
    raise ImportError(
        "HEIC support requires pillow-heif and piexif. "
        "Install with: pip install pillow-heif piexif"
    ) from e

from .exif_common import prepare_pil_exif_update, safe_replace_pil_image

_registered = False


def _ensure_heif_registered() -> None:
    global _registered
    if not _registered:
        try:
            from pillow_heif import register_heif_opener

            register_heif_opener(thumbnails=False)
            _registered = True
        except ImportError as e:
            raise ImportError(
                "HEIC support requires pillow-heif. Install with: pip install pillow-heif"
            ) from e


def update_heic_exif(
    file_path: str,
    date_time: datetime,
    *,
    overwrite_exif: bool = False,
    verbose: bool = False,
    dry_run: bool = False,
) -> tuple[bool, str | None, bool]:
    """Update or add EXIF DateTimeOriginal to a HEIC/HEIF file."""
    _ensure_heif_registered()

    if dry_run:
        if verbose:
            print(f"    [DRY-RUN] Would update EXIF DateTimeOriginal for: {Path(file_path).name}")
        return (True, None, False)

    with Image.open(file_path) as img:
        exif_dict, skip_reason, overwrote = prepare_pil_exif_update(
            img.info.get("exif"), date_time, overwrite_exif
        )
        if skip_reason:
            return (False, skip_reason, False)

        new_exif_bytes = piexif.dump(exif_dict)
        safe_replace_pil_image(img, file_path, exif=new_exif_bytes)

    return (True, None, overwrote)
