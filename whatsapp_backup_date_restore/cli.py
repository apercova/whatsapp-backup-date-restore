"""CLI entry point for whatsapp-backup-date-restore."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from whatsapp_backup_date_restore import __version__
from whatsapp_backup_date_restore.inspect import inspect_dates
from whatsapp_backup_date_restore.processor import (
    Config,
    ProcessResult,
    Processor,
    date_to_epoch,
    extract_date_from_filename,
    format_zone_display,
    get_image_video_files,
    resolve_zone,
)


def main() -> int:
    """Main entry point."""
    parser = argparse.ArgumentParser(
        prog="wappdr",
        description="Extract creation dates from WhatsApp media filenames and restore EXIF/video metadata.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Process all media in current directory
  wappdr

  # Process specific directory
  wappdr -d ./whatsapp_backup

  # Process single file
  wappdr -f IMG-20250122-WA0003.jpg

  # Save to output directory
  wappdr -d ./media --out ./processed_media

  # Dry-run mode (preview changes)
  wappdr -d ./media --dry-run

  # Interpret parsed date as UTC, convert to target zone
  wappdr -z=UTC -d ./media
  wappdr -z=America/Mexico_City -d ./media

  # Inspect EXIF dates in a file
  wappdr --inspect photo.jpg

Supported Formats:
  Images: JPG, JPEG, HEIC, HEIF, PNG, TIFF
  Videos: MP4, MOV, M4V, 3GP

WhatsApp Filename Patterns:
  Images: IMG-YYYYMMDD-WA####.ext, IMG_YYYYMMDD_HHMMSS[mmm].ext
  Videos: VID-YYYYMMDD-WA####.ext, VID_YYYYMMDD_HHMMSS[mmm].ext
  Generic: [-_]YYYYMMDD_HHMMSS.ext, [-_]10/13digits (epoch)
  WhatsApp Image/Video YYYY-MM-DD at H.MM.SS AM|PM.ext

ISO date/time extraction (fallback when default patterns fail):
  --isodate                    try '(\\d{4}-\\d{2}-\\d{2})' when default patterns fail
  --isotime                    try '(\\d{2}[.:]\\d{2}[.:]\\d{2})' to augment date with time
        """,
    )

    parser.add_argument("-f", "--file", help="Path to a specific file to process")
    parser.add_argument("-d", "--dir", default=".", help="Input directory (default: current directory)")
    parser.add_argument("-ow", "--overwrite-exif", action="store_true", help="Overwrite existing EXIF data (replaces all metadata with dates only)")
    parser.add_argument("-y", "--yes", action="store_true", help="Skip confirmation prompt when using -ow")
    parser.add_argument("-o", "--out", help="Output directory for processed files")
    parser.add_argument(
        "--isodate",
        action="store_true",
        help="Try default regex for YYYY-MM-DD when default patterns fail",
    )
    parser.add_argument(
        "--isotime",
        action="store_true",
        help="Try default regex for HH:MM:SS to augment date with time",
    )
    parser.add_argument(
        "-z",
        "--zone-offset",
        nargs="?",
        default=None,
        const="UTC",
        metavar="OFFSET",
        help="Treat parsed date as local in this zone. Omit for local; -z alone for UTC; -z=America/Mexico_City etc",
    )
    parser.add_argument(
        "--inspect",
        metavar="FILE",
        help="Display EXIF/video date metadata for the given file",
    )
    parser.add_argument("-s", "--silent", action="store_true", help="Suppress output")
    parser.add_argument("--dry-run", action="store_true", help="Preview changes without modifying files")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    args = parser.parse_args()

    if args.inspect:
        path = Path(args.inspect)
        if not path.exists():
            print(f"✗ Error: file not found: {path}", file=sys.stderr)
            return 1
        if not path.is_file():
            print(f"✗ Error: not a file: {path}", file=sys.stderr)
            return 1
        zone = resolve_zone(args.zone_offset)
        try:
            fields = inspect_dates(str(path), zone=zone)
        except (ValueError, ImportError) as e:
            print(f"✗ Error: {e}", file=sys.stderr)
            return 1
        print(f"Using timezone: {format_zone_display(zone)}")
        print()
        print(f"{path.name}")
        for label, val in [
            ("DateTime", fields.datetime_),
            ("DateTimeOriginal", fields.datetime_original),
            ("DateTimeDigitized", fields.datetime_digitized),
            ("CreationTime", fields.creation_time),
        ]:
            if val:
                print(f"  {label}: {val}")
        if not any([fields.datetime_, fields.datetime_original, fields.datetime_digitized, fields.creation_time]):
            print("  (no date metadata found)")
        return 0

    isodate_regex = r"(\d{4}-\d{2}-\d{2})" if args.isodate else None
    isotime_regex = r"(\d{2}[.:]\d{2}[.:]\d{2})" if args.isotime else None

    zone = resolve_zone(args.zone_offset)

    if not args.silent:
        print(f"Using timezone: {format_zone_display(zone)}", flush=True)
        print(flush=True)

    if args.file and args.dir != ".":
        print("✗ Warning: -f flag is set, -d flag will be ignored", file=sys.stderr)

    # Get input paths
    if args.file:
        input_paths = [args.file]
    else:
        if not args.silent:
            print("Scanning directory for media files...")
        try:
            input_paths = get_image_video_files(args.dir)
        except OSError as e:
            print(f"✗ Error reading directory: {e}", file=sys.stderr)
            return 1

    if not input_paths:
        print("No image or video files found to process")
        return 0

    if args.overwrite_exif and not args.yes:
        print(file=sys.stderr)
        print("✗ WARNING: -ow will REPLACE all EXIF metadata with dates only.", file=sys.stderr)
        print("         Camera info, GPS, and other metadata will be REMOVED.", file=sys.stderr)
        print("         Original files will be MODIFIED IN PLACE.", file=sys.stderr)
        print("         Without -ow, only date fields are updated (other metadata preserved).", file=sys.stderr)
        print(file=sys.stderr)
        try:
            reply = input("Proceed? [y/N]: ").strip().lower()
        except EOFError:
            print("✗ Aborted (no input).", file=sys.stderr)
            return 1
        if reply not in ("y", "yes"):
            print("✗ Aborted.", file=sys.stderr)
            return 1

    if not args.silent:
        print(f"Found {len(input_paths)} file(s) to process", flush=True)
        print(flush=True)

    config = Config(
        overwrite_exif=args.overwrite_exif,
        output_dir=args.out or "",
        input_dir=args.dir,
        verbose=not args.silent,
        dry_run=args.dry_run,
        isodate_regex=isodate_regex,
        isotime_regex=isotime_regex,
        zone_offset=zone,
    )

    if config.dry_run:
        print("DRY-RUN MODE: No files will be modified")
        print()

    proc = Processor(config)
    results = []

    for i, p in enumerate(input_paths, 1):
        date_str = None
        epoch = None
        if config.verbose:
            try:
                date_str, from_epoch = extract_date_from_filename(
                    Path(p).name,
                    isodate_regex=isodate_regex,
                    isotime_regex=isotime_regex,
                )
                epoch = date_to_epoch(date_str, from_epoch, zone)
            except ValueError as e:
                results.append(ProcessResult(input_file=p, output_file="", success=False, error=e))
                print(f"{'error':<8} | {p} | | {e}", flush=True)
                if i < len(input_paths):
                    print(flush=True)
                continue

        r = proc.process_file(p)
        results.append(r)

        if config.verbose or not r.success:
            if r.success:
                result_col = "skip    " if r.skipped else "success "
            else:
                result_col = "error   "
            date_col = f"({epoch})[{date_str}]" if date_str is not None and epoch is not None else ""
            if r.success:
                if r.skipped and r.skipped_reason:
                    reason_col = f" | {r.skipped_reason}"
                elif r.metadata_overwritten:
                    reason_col = " | Metadata overwritten"
                else:
                    reason_col = ""
                print(f"{result_col} | {p} | {date_col}{reason_col}", flush=True)
            else:
                err_msg = str(r.error) if r.error else ""
                print(f"{result_col} | {p} | {date_col} | {err_msg}", flush=True)

        if config.verbose and i < len(input_paths):
            print(flush=True)

    success_count = sum(1 for r in results if r.success)
    fail_count = sum(1 for r in results if not r.success)

    if config.dry_run:
        summary = f"Dry-run complete: {success_count} files would be processed"
        if fail_count:
            summary += f", {fail_count} would fail"
        summary += f" (out of {len(results)} total)"
        print(f"\n{summary}")
        print("Run without --dry-run to apply changes")
    else:
        summary = f"Processing complete: {success_count} successful"
        if fail_count:
            summary += f", {fail_count} failed"
        summary += f" (out of {len(results)} total)"
        print(f"\n{summary}")

    return 1 if fail_count else 0
