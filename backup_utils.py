"""Portable, streaming application-data backup and restore helpers.

The archive is a logical snapshot of the SQLAlchemy application tables. It is
not a raw PostgreSQL physical backup. It is portable between PostgreSQL builds
that share the same application schema and includes document bytes.
"""
from __future__ import annotations

import base64
import datetime as dt
import decimal
import hashlib
import json
import os
import re
import zipfile
from sqlalchemy import delete, insert, select, func

FORMAT_NAME = "frieden-proxy-logical-backup"
FORMAT_VERSION = 1


def _encode(value):
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, decimal.Decimal):
        return {"__fp_type__": "decimal", "value": str(value)}
    if isinstance(value, dt.datetime):
        return {"__fp_type__": "datetime", "value": value.isoformat()}
    if isinstance(value, dt.date):
        return {"__fp_type__": "date", "value": value.isoformat()}
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"__fp_type__": "bytes", "value": base64.b64encode(bytes(value)).decode("ascii")}
    return {"__fp_type__": "string", "value": str(value)}


def _decode(value):
    if not isinstance(value, dict) or "__fp_type__" not in value:
        return value
    kind, raw = value.get("__fp_type__"), value.get("value")
    if kind == "decimal":
        return decimal.Decimal(raw)
    if kind == "datetime":
        return dt.datetime.fromisoformat(raw)
    if kind == "date":
        return dt.date.fromisoformat(raw)
    if kind == "bytes":
        return base64.b64decode(raw.encode("ascii"), validate=True)
    return raw


def export_database(engine, metadata, output_path, *, app_version="unknown", chunk_size=500):
    """Write a ZIP containing one JSONL stream per table and a SHA-256 manifest.

    All tables are read through one connection inside one transaction. PostgreSQL
    uses REPEATABLE READ so rows across tables represent a consistent snapshot.
    """
    tables = list(metadata.sorted_tables)
    manifest = {
        "format": FORMAT_NAME,
        "format_version": FORMAT_VERSION,
        "app_version": str(app_version),
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "tables": [],
    }
    connection = engine.connect()
    try:
        if engine.dialect.name == "postgresql":
            connection = connection.execution_options(isolation_level="REPEATABLE READ")
        with connection.begin():
            with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
                for table in tables:
                    filename = f"data/{table.name}.jsonl"
                    digest = hashlib.sha256()
                    row_count = 0
                    with archive.open(filename, "w") as member:
                        result = connection.execution_options(stream_results=True).execute(select(table))
                        while True:
                            rows = result.fetchmany(chunk_size)
                            if not rows:
                                break
                            for row in rows:
                                item = {column.name: _encode(row._mapping[column.name]) for column in table.columns}
                                line = (json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
                                member.write(line)
                                digest.update(line)
                                row_count += 1
                        result.close()
                    manifest["tables"].append({
                        "name": table.name, "rows": row_count, "file": filename,
                        "sha256": digest.hexdigest(),
                    })
                archive.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))
    finally:
        connection.close()
    return manifest


def inspect_backup(path):
    with zipfile.ZipFile(path, "r") as archive:
        member_names = [item.filename for item in archive.infolist()]
        if member_names.count("manifest.json") != 1:
            raise ValueError("The backup must contain exactly one manifest.json file.")
        if len(member_names) != len(set(member_names)):
            raise ValueError("The backup archive contains duplicate file entries.")
        manifest_info = archive.getinfo("manifest.json")
        if manifest_info.file_size > 2 * 1024 * 1024:
            raise ValueError("The backup manifest is unexpectedly large.")
        manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError("The backup manifest must be a JSON object.")
        if manifest.get("format") != FORMAT_NAME or manifest.get("format_version") != FORMAT_VERSION:
            raise ValueError("This is not a supported FRIEDEN PROXY logical backup.")
        entries = manifest.get("tables", [])
        if not isinstance(entries, list) or not entries or any(not isinstance(item, dict) for item in entries):
            raise ValueError("The backup manifest contains no valid table entries.")
        names = [item.get("name") for item in entries]
        if any(not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) for name in names):
            raise ValueError("The backup manifest contains an invalid table name.")
        if len(names) != len(set(names)):
            raise ValueError("The backup manifest contains duplicate table names.")
        filenames = [item.get("file") for item in entries]
        if any(not isinstance(name, str) for name in filenames):
            raise ValueError("The backup manifest contains an invalid data-file name.")
        if len(filenames) != len(set(filenames)):
            raise ValueError("The backup manifest maps multiple tables to the same data file.")
        bad_member = archive.testzip()
        if bad_member:
            raise ValueError(f"ZIP integrity validation failed for {bad_member}.")
        for table in entries:
            if isinstance(table.get("rows"), bool) or not isinstance(table.get("rows"), int) or table["rows"] < 0:
                raise ValueError("The backup manifest contains an invalid row count.")
            if not isinstance(table.get("sha256"), str) or not re.fullmatch(r"[a-fA-F0-9]{64}", table["sha256"]):
                raise ValueError("The backup manifest contains an invalid checksum value.")
            filename = table.get("file", "")
            expected_filename = f"data/{table['name']}.jsonl"
            if filename != expected_filename or ".." in filename or filename not in member_names:
                raise ValueError("The backup archive contains an invalid table entry.")
            digest = hashlib.sha256()
            with archive.open(filename, "r") as member:
                for chunk in iter(lambda: member.read(1024 * 1024), b""):
                    digest.update(chunk)
            if digest.hexdigest() != table.get("sha256"):
                raise ValueError(f"Backup integrity verification failed for {table.get('name')}.")
        return manifest


def restore_database(engine, metadata, path, *, require_empty=False, clear_existing=False):
    """Restore a logical backup into an empty target DB, or explicitly clear it.

    Callers must require a strong out-of-band confirmation before using
    clear_existing=True. The routine intentionally has no web-facing default.
    """
    manifest = inspect_backup(path)
    tables = list(metadata.sorted_tables)
    model_tables = {table.name: table for table in tables}
    backup_names = {item["name"] for item in manifest.get("tables", [])}
    unknown = backup_names - set(model_tables)
    if unknown:
        raise ValueError("Backup contains tables that are not part of this application version: " + ", ".join(sorted(unknown)))
    with zipfile.ZipFile(path, "r") as archive:
        with engine.begin() as connection:
            counts = {table.name: connection.execute(select(func.count()).select_from(table)).scalar_one() for table in tables}
            non_empty = {name: count for name, count in counts.items() if count}
            if require_empty and non_empty and not clear_existing:
                raise ValueError("Restore target is not empty. Use a new empty database or explicitly confirm clearing it.")
            if clear_existing:
                for table in reversed(tables):
                    connection.execute(delete(table))
            elif non_empty:
                raise ValueError("Restore target must be empty to avoid mixing records from different backups.")
            entry_by_name = {item["name"]: item for item in manifest.get("tables", [])}
            for table in tables:
                table_info = entry_by_name.get(table.name)
                if table_info is None:
                    continue  # tables introduced after this backup remain empty
                rows = []
                with archive.open(table_info["file"], "r") as member:
                    for line_number, raw_line in enumerate(member, start=1):
                        if not raw_line.strip():
                            continue
                        record = json.loads(raw_line.decode("utf-8"))
                        if not isinstance(record, dict):
                            raise ValueError(f"Invalid row data in {table.name} at line {line_number}.")
                        extra_columns = set(record) - set(table.c.keys())
                        if extra_columns:
                            raise ValueError(f"Backup table {table.name} contains unsupported columns: {', '.join(sorted(extra_columns))}.")
                        rows.append({key: _decode(value) for key, value in record.items()})
                        if len(rows) >= 500:
                            connection.execute(insert(table), rows)
                            rows.clear()
                if rows:
                    connection.execute(insert(table), rows)
            expected_rows = {item["name"]: item.get("rows", 0) for item in manifest.get("tables", [])}
            for table_name, expected_count in expected_rows.items():
                actual_count = connection.execute(select(func.count()).select_from(model_tables[table_name])).scalar_one()
                if actual_count != expected_count:
                    raise ValueError(f"Restore row-count verification failed for {table_name}: expected {expected_count}, restored {actual_count}.")
            if engine.dialect.name == "postgresql":
                # Explicit primary keys are restored; align serial sequences to avoid
                # duplicate-key errors on the next insert.
                for table in tables:
                    for column in table.columns:
                        if column.primary_key and getattr(column.type, "python_type", None) is int:
                            connection.execute(
                                select(func.setval(func.pg_get_serial_sequence(table.name, column.name),
                                                   func.coalesce(select(func.max(column)).select_from(table).scalar_subquery(), 1),
                                                   select(func.count()).select_from(table).scalar_subquery() > 0))
                            )
    return manifest
