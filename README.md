# whatsapp-backup-date-restore

A Python CLI tool to restore EXIF metadata and creation dates from backup/exported media.   
WhatsApp, ( adn Google Photos backup 🫣) strip EXIF data from images and videos leaving date/time in the file names.     

— **whatsapp-backup-date-restore** extracts this date and applies it to your media files.

## Features

- **Date extraction**: Automatically extracts creation dates from WhatsApp filename patterns
- **EXIF restoration**: Writes EXIF DateTimeOriginal metadata to JPEG, HEIC, PNG, and TIFF images
- **Video metadata**: Updates creation dates in MP4/MOV/3GP video files
- **Batch processing**: Process entire directories or individual files

### Supported formats

- **Images**: JPG, JPEG, HEIC, HEIF, PNG, TIFF
- **Videos**: MP4, MOV, M4V, 3GP

### WhatsApp filename patterns

| Pattern | Example |
|---------|---------|
| `IMG-YYYYMMDD-WA####.ext` | `IMG-20250122-WA0003.jpg` → 2025-01-22 |
| `VID-YYYYMMDD-WA####.ext` | `VID-20240415-WA0010.mp4` → 2024-04-15 |
| `IMG_YYYYMMDD_HHMMSS[mmm].ext` | `IMG_20250319_134351451.jpg` → 2025-03-19 13:43:51 |
| `VID_YYYYMMDD_HHMMSS[mmm].ext` | `VID_20250319_134351451.mp4` → 2025-03-19 13:43:51 |
| `[-_]YYYYMMDD_HHMMSS.ext` | `PSX_20250123_145706.jpg` → 2025-01-23 14:57:06 |
| `[-_]13digits` (epoch ms) | `IMG_1739319754755.jpg` → 2025-02-12 00:22:34 |
| `[-_]10digits` (epoch sec) | `photo_1739319754.jpg` → 2025-02-12 00:22:34 |
| `WhatsApp Image YYYY-MM-DD [at] H.MM.SS AM\|PM.ext` | `WhatsApp Image 2025-01-22 15.30.45 PM.jpg` → 2025-01-22 15:30:45 |
| `WhatsApp Video YYYY-MM-DD [at] H.MM.SS AM\|PM.ext` | `WhatsApp Video 2024-04-15 10.15.30 AM.mp4` → 2024-04-15 10:15:30 |

## Installation

### Clone repository
```bash
# Clone repository
git clone https://github.com/apercova/whatsapp-backup-date-restore.git
cd whatsapp-backup-date-restore
```

### Install
```bash
# With pip:
pip install -e .

# With uv:
uv pip install -e .
```

**pipx** (recommended for global install):

```bash
pipx install .
```

### Run
```bash
# Run wappdr (short command)
wappdr -h

# ... or whatsapp-backup-date-restore from anywhere
whatsapp-backup-date-restore -h

# ... or python main.py from the project directory:
python main.py -h
```

### Dependencies

**HEIC support**: Requires `pillow-heif` and `piexif`. If you see `No module named 'piexif'`, install with:

```bash
pip install pillow-heif piexif
```



Or use a virtual environment: `python -m venv .venv && source .venv/bin/activate` (or `.venv\Scripts\activate` on Windows), then `pip install -e .`

## Usage

### Basic examples

```bash
# Process all media in current directory
wappdr

# Process specific directory
wappdr -d ./whatsapp_backup

# Process single file
wappdr -f IMG-20250122-WA0003.jpg

# Save to output directory (copies files and updates metadata)
wappdr -d ./media --out ./processed_media

# Preview changes without modifying files
wappdr -d ./media --dry-run
```

### ISO date/time extraction

When default patterns don't match, `--isodate` and `--isotime` add fallback extraction for ISO-style dates. Both are flags (no values):

| Flag | Default regex | Purpose |
|------|---------------|---------|
| `--isodate` | `(\d{4}-\d{2}-\d{2})` | Extract YYYY-MM-DD from filename |
| `--isotime` | `(\d{2}[.:]\d{2}[.:]\d{2})` | Extract HH:MM:SS or HH.MM.SS to augment a date |

Both are tried **after** default patterns fail. Use `--isotime` with `--isodate` to add time to date-only matches.

```bash
wappdr --isodate --isotime -d ./media
```

**Examples of filenames** that match with `--isodate --isotime`:
- `photo_2025-01-22.jpg` → 2025-01-22
- `screenshot_2025-01-22_14.30.00.png` → 2025-01-22 14:30:00

### Timezone

Parsed dates are treated as local time. Use `-z` to specify the source timezone:

| Format | Examples |
|--------|----------|
| **Omit** | Use system local timezone (default) |
| **UTC** | `-z` or `-z=UTC` or `-z=Z` |
| **IANA name** | `-z=America/Mexico_City`, `-z=Europe/London`, `-z=Asia/Tokyo` |
| **Offset** | `-z=-06:00`, `-z=+02:00`, `-z=+0530` (India) |
| **Local** | `-z=LOCAL` (explicit local) |

```bash
# Treat dates as UTC
wappdr -z -d ./media

# IANA timezone (region/city)
wappdr -z=America/Mexico_City -d ./media
wappdr -z=Europe/Paris -d ./media
wappdr -z=Asia/Kolkata -d ./media

# UTC offset (hours:minutes)
wappdr -z=-06:00 -d ./media
wappdr -z=+02:00 -d ./media
wappdr -z=+0530 -d ./media   # India (5h 30m)
```

### Inspect file metadata

View EXIF and video date fields (DateTime, DateTimeOriginal, DateTimeDigitized, CreationTime) for a file:

```bash
# Display metadata (dates shown in local timezone)
wappdr --inspect photo.jpg

# Display in UTC
wappdr --inspect photo.jpg -z

# Display in a specific timezone
wappdr --inspect photo.jpg -z=America/Mexico_City
wappdr --inspect video.mp4 -z=-06:00
```

`-z` uses the same timezone formats as processing (see Timezone above): IANA names, offsets, or `-z` alone for UTC.

### Overwrite EXIF (-ow)

By default, files that already have EXIF date metadata are skipped. Use `-ow` (or `--overwrite-exif`) to force overwrite: replace **all** EXIF with dates only. Camera info, GPS, and other metadata are removed. Original files are modified in place.

When you run with `-ow`, a confirmation prompt is shown:

```
✗ WARNING: -ow will REPLACE all EXIF metadata with dates only.
         Camera info, GPS, and other metadata will be REMOVED.
         Original files will be MODIFIED IN PLACE.
         Without -ow, only date fields are updated (other metadata preserved).

Proceed? [y/N]:
```

Use `-y` (or `--yes`) to skip the prompt and proceed without confirmation:

```bash
wappdr -ow -y -d ./media
```

## Output format

Each file is logged as a single pipe-separated line:

| Column | Description |
|--------|-------------|
| 1 | Result : `success` (updated), `skip` (skipped), or `error` |
| 2 | File path |
| 3 | Parsed date: `(epoch)[YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS]` |
| 4 | Optional: error message or skip reason |

Examples:

```
success  | /path/to/IMG-20250502-WA0005.jpg | (1746165600)[2025-05-02]
skip     | /path/to/IMG-20250502-WA0005.jpg | (1746165600)[2025-05-02] | EXIF date fields already present
error    | /path/to/badname.jpg | | No pattern matched filename: [badname.jpg]
```

## All Options

| Flag | Description |
|------|-------------|
| `-f`, `--file` | Path to a specific file to process |
| `-d`, `--dir` | Input directory (default: current directory) |
| `-o`, `--out` | Output directory for processed files |
| `-z`, `--zone-offset` | Timezone for parsed dates: omit for local; `-z` for UTC; `-z=America/Mexico_City` (IANA); `-z=-06:00` (offset) |
| `--inspect` | Display EXIF/video date metadata for the given file; use `-z` to show dates in a specific timezone |
| `-ow`, `--overwrite-exif` | Replace entire EXIF with dates only; removes camera, GPS, and other metadata. Asks confirmation before proceeding. |
| `-y`, `--yes` | Skip the confirmation prompt when using `-ow`; proceed without asking |
| `--isodate` | Try default regex for YYYY-MM-DD when default patterns fail |
| `--isotime` | Try default regex for HH:MM:SS to augment date (use with --isodate) |
| `-s`, `--silent` | Suppress output |
| `--dry-run` | Preview changes without modifying files |

## Implementation notes

- **Skip behavior**: Files that already have EXIF date fields (DateTime, DateTimeOriginal, DateTimeDigitized) or video creation time are skipped. Use `-ow` to force overwrite.
- **Default behavior**: Modifies files in place. Only updates DateTimeOriginal and DateTimeDigitized; never overwrites other EXIF (camera, GPS, etc.). If date merge fails, original EXIF is preserved.
- **JPEG, HEIC, PNG, TIFF**: Safe write (temp file then replace)—original never corrupted on failure
- **HEIC/HEIF**: Full EXIF support via pillow-heif + piexif; same merge behavior (update dates, preserve other metadata)
- **PNG**: Full EXIF support via eXIf chunk (Pillow + piexif); same merge behavior
- **TIFF**: Full EXIF support (Pillow + piexif); same merge behavior
- **MP4/MOV/M4V/3GP**: Updates creation metadata in the `mvhd` atom

## License

MIT
