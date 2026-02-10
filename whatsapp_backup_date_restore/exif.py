"""EXIF metadata handling for JPEG images."""

from __future__ import annotations

import os
from .exif_common import _has_date_fields, SKIP_REASON_DATE_FIELDS
import struct
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

# JPEG markers
MARKER_SOI = 0xD8
MARKER_EOI = 0xD9
MARKER_APP1 = 0xE1
MARKER_SOF0, MARKER_SOF1, MARKER_SOF2, MARKER_SOF3 = 0xC0, 0xC1, 0xC2, 0xC3

# EXIF tag IDs
TAG_IMAGE_WIDTH = 0x0100
TAG_IMAGE_LENGTH = 0x0101
TAG_ORIENTATION = 0x0112
TAG_EXIF_IFD = 0x8769
TAG_DATETIME_ORIGINAL = 0x9003

# Tag types
TYPE_ASCII = 2
TYPE_SHORT = 3
TYPE_LONG = 4


@dataclass
class JpegSegment:
    """JPEG segment structure."""

    marker: int
    length: int
    payload: bytes


def _format_datetime_original(dt: datetime) -> bytes:
    """Format datetime as EXIF DateTimeOriginal: YYYY:MM:DD HH:MM:SS + null."""
    return (dt.strftime("%Y:%m:%d %H:%M:%S") + "\x00").encode("ascii")


def _create_tag_entry(tag_id: int, tag_type: int, count: int, value: int) -> bytes:
    """Create a 12-byte EXIF tag entry (little-endian)."""
    return struct.pack("<HHII", tag_id, tag_type, count, value)


def _create_ifd(entries: list[bytes], next_ifd_offset: int) -> bytes:
    """Create IFD: [count (2)] + [entries (12*N)] + [next IFD (4)]."""
    count = len(entries)
    buf = struct.pack("<H", count)
    buf += b"".join(entries)
    buf += struct.pack("<I", next_ifd_offset)
    return buf


def _create_tiff_header(ifd_offset: int) -> bytes:
    """Create 8-byte TIFF header: II (little-endian) + magic 42 + IFD offset."""
    return b"II" + struct.pack("<HI", 42, ifd_offset)


def _create_exif_segment(date_time: datetime) -> bytes:
    """Create EXIF APP1 segment payload. Format: Exif\\0\\0 + TIFF + IFD0 + ExifIFD + data."""
    date_time_bytes = _format_datetime_original(date_time)

    ifd0_offset = 8
    exif_ifd_offset = ifd0_offset + 2 + 4 * 12 + 4
    date_time_offset = exif_ifd_offset + 2 + 1 * 12 + 4

    ifd0_entries = [
        _create_tag_entry(TAG_IMAGE_WIDTH, TYPE_LONG, 1, 0),
        _create_tag_entry(TAG_IMAGE_LENGTH, TYPE_LONG, 1, 0),
        _create_tag_entry(TAG_ORIENTATION, TYPE_SHORT, 1, 1),
        _create_tag_entry(TAG_EXIF_IFD, TYPE_LONG, 1, exif_ifd_offset),
    ]
    exif_ifd_entries = [
        _create_tag_entry(TAG_DATETIME_ORIGINAL, TYPE_ASCII, len(date_time_bytes), date_time_offset),
    ]

    ifd0 = _create_ifd(ifd0_entries, 0)
    exif_ifd = _create_ifd(exif_ifd_entries, 0)
    tiff_header = _create_tiff_header(ifd0_offset)

    return b"Exif\x00\x00" + tiff_header + ifd0 + exif_ifd + date_time_bytes


def _parse_jpeg_segments(data: bytes) -> list[JpegSegment]:
    """Parse JPEG and extract segments (stops at SOF markers)."""
    if len(data) < 2 or data[0] != 0xFF or data[1] != MARKER_SOI:
        raise ValueError("Invalid JPEG: missing SOI marker")

    segments: list[JpegSegment] = []
    pos = 2

    while pos < len(data):
        while pos < len(data) - 1 and (
            data[pos] != 0xFF or data[pos + 1] == 0xFF or data[pos + 1] == 0x00
        ):
            pos += 1

        if pos >= len(data) - 1:
            break

        marker = data[pos + 1]

        if marker == MARKER_EOI:
            break
        if MARKER_SOF0 <= marker <= MARKER_SOF3:
            break

        if pos + 3 >= len(data):
            raise ValueError("Invalid JPEG: incomplete segment length")

        length = struct.unpack(">H", data[pos + 2 : pos + 4])[0]
        if length < 2:
            raise ValueError("Invalid JPEG: invalid segment length")

        payload_end = pos + 2 + length
        if payload_end > len(data):
            raise ValueError("Invalid JPEG: segment extends beyond file")

        payload = bytes(data[pos + 4 : payload_end])
        segments.append(JpegSegment(marker=marker, length=length, payload=payload))
        pos = payload_end

    return segments


def _find_app1_segment(segments: list[JpegSegment]) -> int:
    """Find EXIF APP1 segment index. Returns -1 if not found."""
    for i, seg in enumerate(segments):
        if seg.marker == MARKER_APP1 and len(seg.payload) >= 6:
            if seg.payload[:6] == b"Exif\x00\x00":
                return i
    return -1


def _reassemble_jpeg(segments: list[JpegSegment], image_data: bytes) -> bytes:
    """Reassemble JPEG from segments and image data."""
    buf = bytearray()
    buf.extend((0xFF, MARKER_SOI))

    for seg in segments:
        buf.append(0xFF)
        buf.append(seg.marker)
        buf.extend(struct.pack(">H", seg.length))
        buf.extend(seg.payload)

    buf.extend(image_data)
    if not image_data or not image_data.endswith(bytes((0xFF, MARKER_EOI))):
        buf.extend((0xFF, MARKER_EOI))

    return bytes(buf)


def _insert_exif_segment(data: bytes, exif_payload: bytes) -> bytes:
    """Insert or replace EXIF APP1 segment in JPEG data."""
    segments = _parse_jpeg_segments(data)
    app1_index = _find_app1_segment(segments)

    app1_length = len(exif_payload) + 2
    new_app1 = JpegSegment(marker=MARKER_APP1, length=app1_length, payload=exif_payload)

    if app1_index >= 0:
        segments[app1_index] = new_app1
    else:
        segments.insert(0, new_app1)

    # Find where segments end in original data
    segments_end = 2
    pos = 2
    while pos < len(data):
        if pos >= len(data) - 1:
            break
        if data[pos] != 0xFF:
            pos += 1
            continue

        marker = data[pos + 1]
        if MARKER_SOF0 <= marker <= MARKER_SOF3 or marker == MARKER_EOI:
            segments_end = pos
            break

        if pos + 3 < len(data):
            length = struct.unpack(">H", data[pos + 2 : pos + 4])[0]
            pos += 2 + length
        else:
            break

    image_data = data[segments_end:]
    return _reassemble_jpeg(segments, image_data)


def update_jpeg_exif(
    file_path: str,
    date_time: datetime,
    *,
    overwrite_exif: bool = False,
    verbose: bool = False,
    dry_run: bool = False,
) -> tuple[bool, str | None, bool]:
    """Update or add EXIF DateTimeOriginal to a JPEG file.
    When EXIF exists and overwrite_exif is False: updates only date fields, preserves other metadata.
    When overwrite_exif is True: replaces entire EXIF with minimal (dates only).
    """
    if dry_run:
        if verbose:
            print(f"    [DRY-RUN] Would update EXIF DateTimeOriginal for: {Path(file_path).name}")
        return (True, None, False)

    with open(file_path, "rb") as f:
        data = f.read()

    if len(data) < 2 or data[0] != 0xFF or data[1] != 0xD8:
        raise ValueError("File is not a valid JPEG")

    date_str = date_time.strftime("%Y:%m:%d %H:%M:%S")
    segments = _parse_jpeg_segments(data)
    app1_index = _find_app1_segment(segments)

    if app1_index >= 0 and not overwrite_exif:
        # Merge: update only date fields, preserve other EXIF
        try:
            import piexif
        except ImportError as e:
            raise ImportError(
                "Merging EXIF (preserving other metadata) requires piexif. "
                "Install with: pip install piexif"
            ) from e

        payload = segments[app1_index].payload
        try:
            exif_dict = piexif.load(payload)
            if _has_date_fields(exif_dict):
                return (False, SKIP_REASON_DATE_FIELDS, False)
            exif_dict.setdefault("0th", {})[piexif.ImageIFD.DateTime] = date_str
            exif_dict.setdefault("Exif", {})[piexif.ExifIFD.DateTimeOriginal] = date_str
            exif_dict.setdefault("Exif", {})[piexif.ExifIFD.DateTimeDigitized] = date_str
            exif_payload = piexif.dump(exif_dict)
        except Exception as e:
            # Cannot merge: do not overwrite existing EXIF
            raise ValueError("Could not merge dates into existing EXIF; existing metadata preserved") from e
    else:
        # No EXIF or overwrite: use minimal EXIF (dates only)
        exif_payload = _create_exif_segment(date_time)

    new_jpeg = _insert_exif_segment(data, exif_payload)

    # Safe write: temp then replace; never corrupts original on failure
    fd, temp_path = tempfile.mkstemp(suffix=Path(file_path).suffix, dir=Path(file_path).parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(new_jpeg)
        os.replace(temp_path, file_path)
    except Exception:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise

    overwrote = app1_index >= 0 and overwrite_exif
    return (True, None, overwrote)
