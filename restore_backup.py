"""Restore a FRIEDEN PROXY logical backup into the configured database.

This command is intentionally offline/CLI-only. It never exposes database
restore through a web request. Restoring clears the target database after the
operator supplies an explicit destructive confirmation flag.
"""
from __future__ import annotations

import argparse
import os
import sys

from backup_utils import inspect_backup, restore_database


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify or restore a FRIEDEN PROXY database backup.")
    parser.add_argument("backup_file", help="Path to a downloaded FRIEDEN PROXY logical backup ZIP")
    parser.add_argument("--verify-only", action="store_true", help="Verify checksums and print the manifest without connecting to a database")
    parser.add_argument("--confirm-destroy-target", action="store_true",
                        help="Required to clear all rows in the DATABASE_URL target before restoring")
    args = parser.parse_args()

    try:
        manifest = inspect_backup(args.backup_file)
    except Exception as exc:
        print(f"Backup verification failed: {exc}", file=sys.stderr)
        return 2

    print(f"Backup format: {manifest['format']} v{manifest['format_version']}")
    print(f"Application version: {manifest.get('app_version', 'unknown')}")
    print(f"Created: {manifest.get('created_at', 'unknown')}")
    print(f"Tables: {len(manifest['tables'])} · rows: {sum(item.get('rows', 0) for item in manifest['tables'])}")
    if args.verify_only:
        print("Backup integrity verified. No database was changed.")
        return 0

    if not args.confirm_destroy_target:
        print("Refusing to restore without --confirm-destroy-target. No database was changed.", file=sys.stderr)
        return 3
    if not os.getenv("DATABASE_URL"):
        print("DATABASE_URL is not set. Set it to the intended restore target database.", file=sys.stderr)
        return 4

    # Importing app creates the schema and runs only forward migrations. The
    # restore then clears that target schema and restores the snapshot rows.
    from app import app, db

    with app.app_context():
        try:
            result = restore_database(db.engine, db.metadata, args.backup_file,
                                      require_empty=False, clear_existing=True)
            print("Restore completed and row counts verified.")
            print(f"Restored {sum(item.get('rows', 0) for item in result['tables'])} rows across {len(result['tables'])} tables.")
            print("Restart the application service and verify login, clients, invoices, payments, documents and permissions.")
            print("Use the same SECRET_KEY as the backup source to preserve application configuration continuity.")
            return 0
        except Exception as exc:
            print(f"Restore failed and the database transaction was rolled back: {exc}", file=sys.stderr)
            return 5


if __name__ == "__main__":
    raise SystemExit(main())
