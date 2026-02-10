"""Inspect EXIF/video metadata dates."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .processor import IMAGE_EXTENSIONS, VIDEO_EXTENSIONS


@dataclass
class DateFields:
    """Date fields from EXIF or video metadata."""

    datetime_: str | None = None  # 0th IFD DateTime
    datetime_original: str | None = None
    datetime_digitized: str | None = None
    creation_time: str | None = None  # Video mvhd


def _format_in_zone(exif_str: str, zone: datetime.tzinfo) -> str:
    """Parse EXIF datetime (YYYY:MM:DD HH:MM:SS), interpret as UTC, convert to zone."""
    # EXIF format: YYYY:MM:DD HH:MM:SS
    dt = datetime.strptime(exif_str[:19].replace(":", "-", 2), "%Y-%m-%d %H:%M:%S")
    dt = dt.replace(tzinfo=timezone.utc).astimezone(zone)
    return dt.strftime("%Y:%m:%d %H:%M:%S")


def inspect_dates(file_path: str, *, zone: datetime.tzinfo | None = None) -> DateFields:
    """Read date metadata from an image or video file.
    Returns a DateFields with available values (None if not present).
    zone: display dates in this timezone (default: local).
    """
    path = Path(file_path)
    ext = path.suffix.lower()
    display_zone = zone or datetime.now().astimezone().tzinfo

    if ext in VIDEO_EXTENSIONS:
        return _inspect_video(file_path, display_zone)
    if ext in IMAGE_EXTENSIONS:
        return _inspect_image(file_path, ext, display_zone)

    raise ValueError(f"Unsupported format for inspect: {ext}")


def _inspect_image(file_path: str, ext: str, zone: datetime.tzinfo) -> DateFields:
    """Read EXIF dates from image file."""
    try:
        import piexif
    except ImportError:
        raise ImportError("Inspect requires piexif. Install with: pip install piexif") from None

    exif_dict = None

    if ext in {".jpg", ".jpeg"}:
        try:
            exif_dict = piexif.load(file_path)
        except Exception:
            pass
    else:
        from PIL import Image

        if ext in {".heic", ".heif", ".heics", ".heifs"}:
            try:
                from pillow_heif import register_heif_opener

                register_heif_opener(thumbnails=False)
            except ImportError:
                raise ImportError(
                    "HEIC inspect requires pillow-heif. Install with: pip install pillow-heif"
                ) from None

        with Image.open(file_path) as img:
            exif_bytes = img.info.get("exif")
            if exif_bytes:
                try:
                    exif_dict = piexif.load(exif_bytes)
                except Exception:
                    pass

    if not exif_dict:
        return DateFields()

    def _get(tag_id: int, ifd: str = "Exif") -> str | None:
        ifd_data = exif_dict.get(ifd, {})
        val = ifd_data.get(tag_id)
        if val is None:
            return None
        s = val.decode("ascii", errors="replace").strip("\x00")
        return s if s else None

    def _get_display(tag_id: int, ifd: str = "Exif") -> str | None:
        raw = _get(tag_id, ifd)
        if not raw:
            return None
        try:
            return _format_in_zone(raw, zone)
        except ValueError:
            return raw

    return DateFields(
        datetime_=_get_display(piexif.ImageIFD.DateTime, "0th"),
        datetime_original=_get_display(piexif.ExifIFD.DateTimeOriginal),
        datetime_digitized=_get_display(piexif.ExifIFD.DateTimeDigitized),
    )


def _inspect_video(file_path: str, zone: datetime.tzinfo) -> DateFields:
    """Read creation time from mp4/mov/m4v/3gp video."""
    with open(file_path, "rb") as f:
        data = f.read()

    if len(data) < 8:
        raise ValueError("File too short to be a valid MP4/MOV/3GP")

    first_type = data[4:8].decode("ascii", errors="replace")
    if first_type != "ftyp":
        raise ValueError("File does not appear to be a valid MP4/MOV/3GP (missing ftyp atom)")

    mvhd_pos = _find_mvhd(data)
    if mvhd_pos < 0:
        return DateFields()

    mvhd_data_start = mvhd_pos + 8
    if len(data) < mvhd_data_start + 4:
        return DateFields()

    version = data[mvhd_data_start]
    creation_time_offset = 4

    QUICKTIME_EPOCH_OFFSET = 2082844800

    if version == 0:
        creation_offset = mvhd_data_start + creation_time_offset
        if creation_offset + 8 > len(data):
            return DateFields()
        qt_time = struct.unpack(">I", data[creation_offset : creation_offset + 4])[0]
    elif version == 1:
        creation_offset = mvhd_data_start + creation_time_offset
        if creation_offset + 16 > len(data):
            return DateFields()
        qt_time = struct.unpack(">Q", data[creation_offset : creation_offset + 8])[0]
    else:
        return DateFields()

    unix_time = qt_time - QUICKTIME_EPOCH_OFFSET
    dt = datetime.fromtimestamp(unix_time, tz=timezone.utc).astimezone(zone)
    creation_str = dt.strftime("%Y:%m:%d %H:%M:%S")

    return DateFields(creation_time=creation_str)


def _find_mvhd(data: bytes) -> int:
    """Find mvhd atom position. Returns -1 if not found."""
    containers = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts", b"udta"}
    pos = 0

    while pos < len(data) - 8:
        size = struct.unpack(">I", data[pos : pos + 4])[0]
        atom_type = data[pos + 4 : pos + 8]

        if atom_type == b"mvhd":
            return pos
        if size == 0:
            break
        if size == 1:
            return -1
        if atom_type in containers and size > 8:
            child_pos = _find_mvhd_in_children(data[pos + 8 : pos + size])
            if child_pos >= 0:
                return pos + 8 + child_pos

        pos += size

    return -1


def _find_mvhd_in_children(data: bytes) -> int:
    containers = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts", b"udta"}
    pos = 0

    while pos < len(data) - 8:
        size = struct.unpack(">I", data[pos : pos + 4])[0]
        atom_type = data[pos + 4 : pos + 8]

        if atom_type == b"mvhd":
            return pos
        if size == 0:
            break
        if size == 1:
            return -1
        if atom_type in containers and size > 8:
            child_pos = _find_mvhd_in_children(data[pos + 8 : pos + size])
            if child_pos >= 0:
                return pos + 8 + child_pos

        pos += size

    return -1
