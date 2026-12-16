"""Restore a FRIEDEN PROXY logical backup into the configured database.

This offline command restores only into a separate, empty recovery database.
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
    parser.add_argument("--restore-into-empty-target", action="store_true",
                        help="Restore into an empty recovery database")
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

    if not args.restore_into_empty_target:
        print("Refusing to restore without --restore-into-empty-target. No database was changed.", file=sys.stderr)
        return 3
    if not os.getenv("DATABASE_URL"):
        print("DATABASE_URL is not set. Set it to the intended restore target database.", file=sys.stderr)
        return 4

    from sqlalchemy import inspect
    from app import app, db, serialize_database_setup

    with app.app_context():
        try:
            with db.engine.begin() as connection:
                serialize_database_setup(connection)
                if inspect(connection).get_table_names():
                    print("Refusing restore: target database contains tables.", file=sys.stderr)
                    return 5
                db.metadata.create_all(connection)
            result = restore_database(db.engine, db.metadata, args.backup_file, require_empty=True)
        except Exception as exc:
            print(f"Restore failed ({type(exc).__name__}). Use a fresh empty recovery database to retry.",
                  file=sys.stderr)
            return 5

    print("Restore completed and row counts verified.")
    print(f"Restored {sum(item['rows'] for item in result['tables'])} rows across {len(result['tables'])} tables.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
