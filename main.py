#!/usr/bin/env python3
"""whatsapp-backup-date-restore - Restore EXIF dates from WhatsApp backup/exported media filenames."""

import sys

from whatsapp_backup_date_restore.cli import main

if __name__ == "__main__":
    sys.exit(main())
