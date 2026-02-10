"""Core file processing logic for WhatsApp media date restoration."""

from __future__ import annotations

import os
import re
import shutil
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .exif import update_jpeg_exif
from .video import update_video_metadata


def resolve_zone(zone_arg: str | None, *, log_error: bool = True) -> datetime.tzinfo:
    """Resolve zone from args. No -z → local. -z with no value → UTC. Invalid → local (log error).
    Returns resolved zone (never None).
    """
    local_tz = datetime.now().astimezone().tzinfo
    if zone_arg is None:
        return local_tz
    try:
        zone = parse_zone_offset(zone_arg)
        return zone if zone is not None else local_tz
    except ValueError as e:
        if log_error:
            print(f"✗ Error: invalid zone: {e}", file=sys.stderr)
        return local_tz


def format_zone_display(zone: datetime.tzinfo | None) -> str:
    """Format zone for display (e.g. UTC-06:00, UTC+00:00, local)."""
    if zone is None:
        return "local"
    td = zone.utcoffset(datetime.now())
    if td is not None:
        h, r = divmod(int(td.total_seconds()), 3600)
        m = abs(r) // 60
        sign = "+" if h >= 0 else "-"
        return f"UTC{sign}{abs(h):02d}:{m:02d}"
    return str(zone)


def parse_zone_offset(s: str | None) -> datetime.tzinfo | None:
    """Parse zone: offset (-06:00, +02:00), IANA name (America/Mexico_City), or Z/UTC/LOCAL."""
    if not s or not s.strip():
        return None
    s = s.strip()
    su = s.upper()
    if su in ("Z", "UTC"):
        return timezone.utc
    if su == "LOCAL":
        return None
    # Try offset format (±HH:MM or ±HHMM)
    if re.match(r"^[+-]?\d", s):
        sign = 1
        rest = s
        if rest.startswith("-"):
            sign = -1
            rest = rest[1:]
        elif rest.startswith("+"):
            rest = rest[1:]
        try:
            if ":" in rest:
                parts = rest.split(":")
                hours = int(parts[0])
                minutes = int(parts[1]) if len(parts) > 1 else 0
            else:
                hours = int(rest[:2]) if len(rest) >= 2 else int(rest) if rest else 0
                minutes = int(rest[-2:]) if len(rest) >= 4 else 0
        except ValueError as e:
            raise ValueError(f"invalid offset '{s}': expected ±HH:MM or ±HHMM") from e
        return timezone(timedelta(hours=sign * hours, minutes=sign * minutes))
    # Try IANA timezone name (e.g. America/Mexico_City)
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(s)
    except Exception as e:
        raise ValueError(f"invalid zone '{s}': expected ±HH:MM, IANA name (e.g. America/Mexico_City), or Z/UTC/LOCAL") from e


@dataclass
class Config:
    """Processor configuration."""

    overwrite_exif: bool = False
    output_dir: str = ""
    input_dir: str = "."
    verbose: bool = True
    dry_run: bool = False
    isodate_regex: str | None = None
    isotime_regex: str | None = None
    zone_offset: datetime.tzinfo | None = None


@dataclass
class ProcessResult:
    """Result of processing a single file."""

    input_file: str
    output_file: str
    success: bool
    error: Exception | None = None
    skipped: bool = False
    skipped_reason: str | None = None
    metadata_overwritten: bool = False


VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".3gp"}
IMAGE_EXTENSIONS = {
    ".jpg", ".jpeg", ".heic", ".heif", ".heics", ".heifs",
    ".png", ".tiff", ".tif",
}
SUPPORTED_EXTENSIONS = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS

# WhatsApp filename patterns: (regex, date_group, time_group, has_am_pm, converter[, has_time_24h][, from_epoch])
FILENAME_PATTERNS = [
    # IMG-YYYYMMDD-WA####
    (r"IMG-(\d{8})-WA", 1, 0, False, lambda d, t, a: _convert_date_format(d)),
    # VID-YYYYMMDD-WA####
    (r"VID-(\d{8})-WA", 1, 0, False, lambda d, t, a: _convert_date_format(d)),
    # IMG_YYYYMMDD_HHMMSS[mmm] (WhatsApp export)
    (
        r"IMG_(\d{8})_(\d{6})(?:\d{3})?",
        1,
        2,
        False,
        lambda d, t, a: _convert_datetime_yyyymmdd_hhmmss(d, t),
        True,  # has_time_24h
    ),
    # VID_YYYYMMDD_HHMMSS[mmm] (WhatsApp export)
    (
        r"VID_(\d{8})_(\d{6})(?:\d{3})?",
        1,
        2,
        False,
        lambda d, t, a: _convert_datetime_yyyymmdd_hhmmss(d, t),
        True,  # has_time_24h
    ),
    # WhatsApp Image YYYY-MM-DD or YYYY_MM_DD [at] H.MM.SS AM|PM
    (
        r"WhatsApp Image (\d{4}[-_]\d{2}[-_]\d{2})\s*?(at|[tT])?\s*?(\d{1,2}\.\d{2}\.\d{2})\s*?(AM|PM)",
        1,
        3,
        True,
        lambda d, t, a: _convert_datetime_format(d.replace("_", "-"), f"{t} {a}"),
    ),
    # WhatsApp Video YYYY-MM-DD or YYYY_MM_DD [at] H.MM.SS AM|PM
    (
        r"WhatsApp Video (\d{4}[-_]\d{2}[-_]\d{2})\s*?(at|[tT])?\s*?(\d{1,2}\.\d{2}\.\d{2})\s*?(AM|PM)",
        1,
        3,
        True,
        lambda d, t, a: _convert_datetime_format(d.replace("_", "-"), f"{t} {a}"),
    ),
        # YYYY-MM-DD or YYYY_MM_DD [at|T] H.MM.SS AM|PM (no prefix/suffix)
    (
        r"(\d{4}[-_]\d{2}[-_]\d{2})\s*?(at|[tT])?\s*?(\d{1,2}\.\d{2}\.\d{2})\s*?(AM|PM)",
        1,
        3,
        True,
        lambda d, t, a: _convert_datetime_format(d.replace("_", "-"), f"{t} {a}"),
    ),
    # YYYY-MM-DD or YYYY_MM_DD [at|T] H.MM.SS (24h, no prefix/suffix)
    (
        r"(\d{4}[-_]\d{2}[-_]\d{2})\s*?(at|[tT])?\s*?(\d{1,2}\.\d{2}\.\d{2})(?!\s*?(?:AM|PM))",
        1,
        3,
        False,
        lambda d, t, a: _convert_datetime_24h(d.replace("_", "-"), t),
        True,  # has_time_24h
    ),
    # Epoch milliseconds: [-_]13digits at end (e.g. IMG_1739319754755.jpg)
    (
        r"[-_](\d{13})$",
        1,
        0,
        False,
        lambda d, t, a: _convert_epoch_ms_to_iso(d),
        False,
        True,  # from_epoch
    ),
    # Epoch seconds: [-_]10digits at end, not followed by digit
    (
        r"[-_](\d{10})(?!\d)$",
        1,
        0,
        False,
        lambda d, t, a: _convert_epoch_secs_to_iso(d),
        False,
        True,  # from_epoch
    ),
    # YYYYMMDD_HHMMSS 24h (e.g. PSX_20250123_145706.jpg)
    (
        r"[-_](\d{8})_(\d{6})",
        1,
        2,
        False,
        lambda d, t, a: _convert_datetime_yyyymmdd_hhmmss(d, t),
        True,  # has_time_24h
    ),
]


def _convert_date_format(date_str: str) -> str:
    """Convert YYYYMMDD to YYYY-MM-DD."""
    if len(date_str) != 8:
        raise ValueError(f"Invalid date format, expected 8 digits: {date_str}")
    return f"{date_str[0:4]}-{date_str[4:6]}-{date_str[6:8]}"


def _convert_datetime_format(date_str: str, time_str: str) -> str:
    """Combine date and time strings into ISO datetime. time_str format: 'H.MM.SS AM|PM'."""
    date_part = datetime.strptime(date_str, "%Y-%m-%d")
    time_part = datetime.strptime(time_str, "%I.%M.%S %p")
    combined = date_part.replace(
        hour=time_part.hour,
        minute=time_part.minute,
        second=time_part.second,
        microsecond=0,
    )
    return combined.strftime("%Y-%m-%dT%H:%M:%S")


def _convert_datetime_24h(date_str: str, time_str: str) -> str:
    """Combine date and time. time_str format: 'H.MM.SS' or 'HH.MM.SS' (24-hour)."""
    date_part = datetime.strptime(date_str, "%Y-%m-%d")
    time_part = datetime.strptime(time_str.replace(".", ":", 2), "%H:%M:%S")
    combined = date_part.replace(
        hour=time_part.hour,
        minute=time_part.minute,
        second=time_part.second,
        microsecond=0,
    )
    return combined.strftime("%Y-%m-%dT%H:%M:%S")


def _convert_epoch_ms_to_iso(epoch_ms_str: str) -> str:
    """Convert epoch milliseconds string to ISO datetime. Returns UTC."""
    epoch_ms = int(epoch_ms_str)
    epoch_secs = epoch_ms / 1000.0
    dt = datetime.fromtimestamp(epoch_secs, tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


def _convert_epoch_secs_to_iso(epoch_secs_str: str) -> str:
    """Convert epoch seconds string to ISO datetime. Returns UTC."""
    epoch_secs = int(epoch_secs_str)
    dt = datetime.fromtimestamp(epoch_secs, tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


def _convert_datetime_yyyymmdd_hhmmss(date_yyyymmdd: str, time_hhmmss: str) -> str:
    """Combine date (YYYYMMDD) and time (HHMMSS). Used for IMG_/VID_YYYYMMDD_HHMMSS format."""
    date_str = _convert_date_format(date_yyyymmdd)  # YYYY-MM-DD
    if len(time_hhmmss) != 6:
        raise ValueError(f"Invalid time format, expected 6 digits: {time_hhmmss}")
    time_str = f"{time_hhmmss[0:2]}:{time_hhmmss[2:4]}:{time_hhmmss[4:6]}"
    return _convert_datetime_24h(date_str, time_str)


def extract_date_from_filename(
    filename: str,
    *,
    isodate_regex: str | None = None,
    isotime_regex: str | None = None,
) -> tuple[str, bool]:
    """Extract date from filename. Always tries default patterns first; additionally tries
    isodate/isotime when specified. Returns (ISO date/datetime string, from_epoch).
    """
    name_without_ext = Path(filename).stem

    def _try_isotime_for_date(iso_date: str) -> tuple[str, bool]:
        """If isotime_regex specified, try to augment date with time from filename."""
        if isotime_regex is not None:
            time_match = re.search(isotime_regex, name_without_ext)
            if time_match:
                time_str = time_match.group(1).strip().replace(".", ":")
                combined = datetime.strptime(f"{iso_date} {time_str}", "%Y-%m-%d %H:%M:%S")
                return (combined.strftime("%Y-%m-%dT%H:%M:%S"), False)
        return (iso_date, False)

    # 1. Always try default patterns first
    for entry in FILENAME_PATTERNS:
        pattern, date_group, time_group, has_am_pm, converter = entry[:5]
        has_time_24h = entry[5] if len(entry) > 5 else False
        from_epoch = entry[6] if len(entry) > 6 else False
        match = re.search(pattern, name_without_ext)
        if match:
            date_str = match.group(date_group)
            if has_am_pm and time_group > 0 and time_group + 1 <= len(match.groups()):
                time_str = match.group(time_group)
                am_pm = match.group(time_group + 1)
                return (converter(date_str, time_str, am_pm), from_epoch)
            if has_time_24h and time_group > 0 and time_group <= len(match.groups()):
                time_str = match.group(time_group)
                return (converter(date_str, time_str, ""), from_epoch)
            iso_date = converter(date_str, "", "")
            return (iso_date, from_epoch) if from_epoch else _try_isotime_for_date(iso_date)

    # 2. Additionally try isodate/isotime when specified
    if isodate_regex is not None:
        date_match = re.search(isodate_regex, name_without_ext)
        if date_match:
            date_str = date_match.group(1).strip()
            return _try_isotime_for_date(date_str)

    raise ValueError(f"No pattern matched filename: [{filename}]")


def _parse_iso_datetime(date_str: str) -> datetime:
    """Parse ISO date or datetime string to datetime."""
    if "T" in date_str:
        return datetime.strptime(date_str, "%Y-%m-%dT%H:%M:%S")
    return datetime.strptime(date_str, "%Y-%m-%d")


def date_to_epoch(date_str: str, from_epoch: bool, zone: datetime.tzinfo | None) -> int:
    """Parse date string, treat as local in zone, return Unix epoch."""
    dt = _parse_iso_datetime(date_str)
    z = zone or datetime.now().astimezone().tzinfo
    if from_epoch:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.replace(tzinfo=z)
    return int(dt.timestamp())


def _copy_file(src: str, dst: str) -> None:
    """Copy file preserving permissions."""
    shutil.copy2(src, dst)


def get_image_video_files(dir_path: str) -> list[str]:
    """Return all image and video files in a directory (non-recursive)."""
    files: list[str] = []
    dir_path = Path(dir_path)

    for path in dir_path.iterdir():
        if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS:
            files.append(str(path))

    return sorted(files)


class Processor:
    """Handles file processing for WhatsApp media."""

    def __init__(self, config: Config) -> None:
        self.config = config

    def process_files(self, file_paths: list[str]) -> list[ProcessResult]:
        """Process multiple files."""
        return [self.process_file(p) for p in file_paths]

    def process_file(self, file_path: str) -> ProcessResult:
        """Process a single file."""
        result = ProcessResult(input_file=file_path, output_file="", success=False)

        try:
            date_str, from_epoch = extract_date_from_filename(
                Path(file_path).name,
                isodate_regex=self.config.isodate_regex,
                isotime_regex=self.config.isotime_regex,
            )
        except ValueError as e:
            result.error = e
            return result

        try:
            parsed_datetime = _parse_iso_datetime(date_str)
        except ValueError as e:
            result.error = ValueError(f"Invalid date format: {e}")
            return result

        # Treat parsed date as LOCAL in the zone. Get epoch from that.
        # Epoch source: already absolute moment (UTC). Others: naive datetime → attach zone.
        zone = self.config.zone_offset or datetime.now().astimezone().tzinfo
        if from_epoch:
            parsed_datetime = parsed_datetime.replace(tzinfo=timezone.utc)
        else:
            parsed_datetime = parsed_datetime.replace(tzinfo=zone)

        try:
            output_path = self._determine_output_path(file_path)
        except OSError as e:
            result.error = e
            return result

        if self.config.dry_run:
            result.output_file = output_path
            result.success = True
            return result

        # Create output directory if needed
        if self.config.output_dir:
            Path(self.config.output_dir).mkdir(parents=True, exist_ok=True)

        # Copy only when --out specifies a different directory
        if output_path != file_path:
            try:
                _copy_file(file_path, output_path)
            except OSError as e:
                result.error = OSError(f"Failed to copy file: {e}")
                return result

        # Update metadata (safe write: temp then replace; never corrupts original on failure)
        try:
            updated, skipped_reason, overwrote = _update_metadata(
                output_path, parsed_datetime, self.config
            )
        except Exception as e:
            if output_path != file_path:
                Path(output_path).unlink(missing_ok=True)
            result.error = e
            return result

        result.output_file = output_path
        result.success = True
        result.skipped = not updated
        result.skipped_reason = skipped_reason
        result.metadata_overwritten = overwrote
        return result

    def _determine_output_path(self, input_path: str) -> str:
        """Determine output file path. In-place by default; --out writes to that directory."""
        if self.config.output_dir:
            return str(Path(self.config.output_dir) / Path(input_path).name)
        return input_path


def _exif_kwargs(config: Config) -> dict:
    """Common kwargs for EXIF update functions."""
    return dict(
        overwrite_exif=config.overwrite_exif,
        verbose=config.verbose,
        dry_run=config.dry_run,
    )


def _update_metadata(
    file_path: str, date_time: datetime, config: Config
) -> tuple[bool, str | None, bool]:
    """Update EXIF or video metadata. Returns (updated, skipped_reason)."""
    ext = Path(file_path).suffix.lower()
    exif_kw = _exif_kwargs(config)

    if ext in VIDEO_EXTENSIONS:
        return update_video_metadata(file_path, date_time, overwrite_exif=config.overwrite_exif)

    if ext in {".jpg", ".jpeg"}:
        return update_jpeg_exif(file_path, date_time, **exif_kw)

    if ext in {".heic", ".heif", ".heics", ".heifs"}:
        from .heic import update_heic_exif

        return update_heic_exif(file_path, date_time, **exif_kw)

    if ext == ".png":
        from .png import update_png_exif

        return update_png_exif(file_path, date_time, **exif_kw)

    if ext in {".tiff", ".tif"}:
        from .tiff import update_tiff_exif

        return update_tiff_exif(file_path, date_time, **exif_kw)

    if config.verbose:
        print(f"    Skipping metadata update for unsupported file type: {Path(file_path).name}")
    return (True, None, False)
