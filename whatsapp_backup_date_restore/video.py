"""Video metadata handling for MP4/MOV/3GP files."""

from __future__ import annotations

import os
import struct
import tempfile
from datetime import datetime
from pathlib import Path

# QuickTime epoch: January 1, 1904 00:00:00 UTC
# Offset from Unix epoch (January 1, 1970) in seconds
QUICKTIME_EPOCH_OFFSET = 2082844800

CONTAINER_ATOMS = {"moov", "trak", "mdia", "minf", "stbl", "edts", "udta"}


def _unix_to_quicktime(unix_time: int) -> int:
    """Convert Unix timestamp to QuickTime timestamp."""
    return unix_time + QUICKTIME_EPOCH_OFFSET


def _find_atom_position(data: bytes, atom_type: str) -> int:
    """Find the byte position of an atom in the file."""
    pos = 0

    while pos < len(data):
        if pos + 8 > len(data):
            break

        size = struct.unpack(">I", data[pos : pos + 4])[0]
        current_type = data[pos + 4 : pos + 8].decode("ascii", errors="replace")

        if current_type == atom_type:
            return pos

        if size == 0:
            break
        if size == 1:
            raise ValueError("Extended size atoms not supported")

        if current_type in CONTAINER_ATOMS and size > 8:
            child_pos = _find_atom_in_children(data[pos + 8 : pos + size], atom_type)
            if child_pos >= 0:
                return pos + 8 + child_pos

        pos += size

    raise ValueError(f"Atom {atom_type} not found")


def _find_atom_in_children(data: bytes, atom_type: str) -> int:
    """Search for an atom within child data."""
    pos = 0

    while pos < len(data):
        if pos + 8 > len(data):
            break

        size = struct.unpack(">I", data[pos : pos + 4])[0]
        current_type = data[pos + 4 : pos + 8].decode("ascii", errors="replace")

        if current_type == atom_type:
            return pos

        if size == 0:
            break
        if size == 1:
            raise ValueError("Extended size atoms not supported")

        if current_type in CONTAINER_ATOMS and size > 8:
            child_pos = _find_atom_in_children(data[pos + 8 : pos + size], atom_type)
            if child_pos >= 0:
                return pos + 8 + child_pos

        pos += size

    return -1


def update_video_metadata(
    file_path: str,
    date_time: datetime,
    *,
    overwrite_exif: bool = False,
) -> tuple[bool, str | None, bool]:
    """Update creation date in MP4/MOV/3GP video files.
    When overwrite_exif is False: skip if creation time is already set (non-zero).
    When overwrite_exif is True: always overwrite.
    """
    with open(file_path, "rb") as f:
        data = bytearray(f.read())

    if len(data) < 8:
        raise ValueError("File too short to be a valid MP4/MOV/3GP")

    first_type = data[4:8].decode("ascii", errors="replace")
    if first_type != "ftyp":
        raise ValueError("File does not appear to be a valid MP4/MOV/3GP (missing ftyp atom)")

    mvhd_pos = _find_atom_position(bytes(data), "mvhd")

    # mvhd structure:
    # - Header: 8 bytes (size + type)
    # - Version: 1 byte (0 or 1)
    # - Flags: 3 bytes
    # - Creation time: 4 bytes (v0) or 8 bytes (v1)
    # - Modification time: 4 bytes (v0) or 8 bytes (v1)
    # ...

    mvhd_data_start = mvhd_pos + 8
    if len(data) < mvhd_data_start + 4:
        raise ValueError("mvhd atom data too short")

    version = data[mvhd_data_start]
    creation_time_offset = 4  # After version (1) + flags (3)

    creation_offset = mvhd_data_start + creation_time_offset
    existing = 0
    if version == 0 and creation_offset + 4 <= len(data):
        existing = struct.unpack(">I", bytes(data[creation_offset : creation_offset + 4]))[0]
    elif version == 1 and creation_offset + 8 <= len(data):
        existing = struct.unpack(">Q", bytes(data[creation_offset : creation_offset + 8]))[0]

    if not overwrite_exif and existing != 0:
        return (False, "creation time already set", False)

    unix_time = int(date_time.timestamp())
    qt_time = _unix_to_quicktime(unix_time)

    if version == 0:
        creation_offset = mvhd_data_start + creation_time_offset
        if creation_offset + 8 > len(data):
            raise ValueError("mvhd atom extends beyond file")
        struct.pack_into(">I", data, creation_offset, qt_time)
        struct.pack_into(">I", data, creation_offset + 4, qt_time)
    elif version == 1:
        creation_offset = mvhd_data_start + creation_time_offset
        if creation_offset + 16 > len(data):
            raise ValueError("mvhd atom extends beyond file")
        struct.pack_into(">Q", data, creation_offset, qt_time)
        struct.pack_into(">Q", data, creation_offset + 8, qt_time)
    else:
        raise ValueError(f"Unsupported mvhd version: {version}")

    # Safe write: temp then replace; never corrupts original on failure
    fd, temp_path = tempfile.mkstemp(suffix=Path(file_path).suffix, dir=Path(file_path).parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(temp_path, file_path)
    except Exception:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise

    overwrote = existing != 0 and overwrite_exif
    return (True, None, overwrote)
