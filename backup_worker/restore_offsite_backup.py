"""Decrypt and restore a FRIEDEN PROXY scheduled off-site pg_dump backup."""
from __future__ import annotations
import argparse
import base64
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from backup_worker import decrypt_file, psycopg_connection_url


def db_parts(url):
    parsed = urlsplit(url)
    query = parse_qs(parsed.query)
    if parsed.scheme not in {"postgres", "postgresql", "postgresql+psycopg"} or not parsed.hostname or not parsed.username or not parsed.path.strip("/"):
        raise ValueError("DATABASE_URL must be a PostgreSQL URL with host, username and database name.")
    return {
        "host": parsed.hostname, "port": str(parsed.port or 5432),
        "database": unquote(parsed.path.lstrip("/")), "username": unquote(parsed.username),
        "password": unquote(parsed.password or ""), "sslmode": (query.get("sslmode") or ["require"])[0],
    }


def main():
    parser = argparse.ArgumentParser(description="Verify/decrypt and restore a FRIEDEN PROXY off-site backup.")
    parser.add_argument("encrypted_file")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--verify-only", action="store_true")
    group.add_argument("--restore-into-empty-target", action="store_true")
    args = parser.parse_args()
    key_text = os.getenv("BACKUP_ENCRYPTION_KEY", "").strip()
    database_url = os.getenv("DATABASE_URL", "").strip()
    if not key_text:
        print("BACKUP_ENCRYPTION_KEY is required.", file=sys.stderr); return 2
    try:
        key = base64.urlsafe_b64decode(key_text.encode("ascii"))
        if len(key) != 32:
            raise ValueError("BACKUP_ENCRYPTION_KEY must decode to 32 bytes.")
        with tempfile.TemporaryDirectory(prefix="fp-restore-") as temp_dir:
            dump = Path(temp_dir) / "database.dump"
            meta = decrypt_file(Path(args.encrypted_file), dump, key)
            print(f"Encrypted backup verified. Decrypted dump size: {meta['plain_size_bytes']} bytes.")
            if args.verify_only:
                check = subprocess.run([os.getenv("PG_RESTORE_BIN", "pg_restore"), "--list", str(dump)],
                                       capture_output=True, text=True)
                if check.returncode != 0:
                    print("pg_restore could not read the dump archive.", file=sys.stderr); return 3
                print("Backup verified. No database was changed."); return 0
            if not database_url:
                print("Set DATABASE_URL to a separate empty recovery database.", file=sys.stderr); return 4
            import psycopg
            with psycopg.connect(psycopg_connection_url(database_url), connect_timeout=20) as connection:
                server_major = int(connection.execute("SHOW server_version_num").fetchone()[0]) // 10000
                table_count = connection.execute("SELECT count(*) FROM pg_catalog.pg_tables WHERE schemaname NOT IN ('pg_catalog','information_schema')").fetchone()[0]
                if table_count:
                    print("Refusing restore: target database is not empty. No data was changed.", file=sys.stderr); return 5
            parts = db_parts(database_url)
            pgpass = Path(temp_dir) / ".pgpass"
            def esc(value): return str(value).replace("\\", "\\\\").replace(":", "\\:").replace("\n", "").replace("\r", "")
            pgpass.write_text(":".join(esc(parts[k]) for k in ("host", "port", "database", "username", "password")) + "\n", encoding="utf-8")
            os.chmod(pgpass, 0o600)
            env = os.environ.copy(); env["PGPASSFILE"] = str(pgpass); env["PGSSLMODE"] = parts["sslmode"]
            client_major_out = subprocess.run([os.getenv("PG_RESTORE_BIN", "pg_restore"), "--version"], capture_output=True, text=True, check=True)
            m = re.search(r"\b(\d+)\.", client_major_out.stdout + client_major_out.stderr)
            if not m or int(m.group(1)) != server_major:
                print("pg_restore major version must match the recovery database major version.", file=sys.stderr); return 6
            command = [os.getenv("PG_RESTORE_BIN", "pg_restore"), "--no-owner", "--no-acl", "--single-transaction", "--exit-on-error",
                       "--host", parts["host"], "--port", parts["port"], "--username", parts["username"],
                       "--dbname", parts["database"], str(dump)]
            subprocess.run(command, env=env, check=True, capture_output=True, timeout=60 * 60)
            print("Restore completed. Verify clients, accounts, quotations, invoices, payments, files and permissions before switching traffic.")
            return 0
    except Exception as exc:
        print(f"Restore operation failed ({type(exc).__name__}).", file=sys.stderr); return 7


if __name__ == "__main__":
    raise SystemExit(main())
