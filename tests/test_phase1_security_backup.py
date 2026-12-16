from __future__ import annotations

import os
import re
import subprocess
import sys
import zipfile
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import (
    Column, ForeignKey, Integer, LargeBinary, MetaData, Numeric, String,
    Table, create_engine, select,
)

from backup_utils import export_database, inspect_backup, restore_database

ROOT = Path(__file__).resolve().parents[1]


def _backup_schema(metadata):
    parent = Table(
        "backup_parent", metadata,
        Column("id", Integer, primary_key=True),
        Column("name", String(80), nullable=False),
    )
    child = Table(
        "backup_child", metadata,
        Column("id", Integer, primary_key=True),
        Column("parent_id", Integer, ForeignKey("backup_parent.id"), nullable=False),
        Column("amount", Numeric(14, 2), nullable=False),
        Column("file_bytes", LargeBinary),
    )
    return parent, child


def test_logical_backup_round_trip_preserves_foreign_keys_decimal_and_documents(tmp_path):
    metadata = MetaData()
    parent, child = _backup_schema(metadata)
    source = create_engine("sqlite://")
    metadata.create_all(source)
    with source.begin() as connection:
        connection.execute(parent.insert(), [{"id": 4, "name": "Frieden sample"}])
        connection.execute(child.insert(), [{
            "id": 9, "parent_id": 4, "amount": Decimal("12500.75"), "file_bytes": b"sample-pdf-bytes",
        }])

    archive_path = tmp_path / "logical-backup.zip"
    manifest = export_database(source, metadata, archive_path, app_version="phase1-test")
    assert manifest["format_version"] == 1
    assert sum(table["rows"] for table in manifest["tables"]) == 2
    assert inspect_backup(archive_path)["app_version"] == "phase1-test"

    target = create_engine("sqlite://")
    metadata.create_all(target)
    restore_database(target, metadata, archive_path, require_empty=True)
    with target.connect() as connection:
        row = connection.execute(select(child)).one()
        assert row.parent_id == 4
        assert row.amount == Decimal("12500.75")
        assert row.file_bytes == b"sample-pdf-bytes"


def test_restore_refuses_nonempty_target_without_explicit_clear(tmp_path):
    metadata = MetaData()
    parent, child = _backup_schema(metadata)
    source = create_engine("sqlite://")
    metadata.create_all(source)
    with source.begin() as connection:
        connection.execute(parent.insert(), [{"id": 1, "name": "Snapshot"}])
    archive_path = tmp_path / "snapshot.zip"
    export_database(source, metadata, archive_path)

    target = create_engine("sqlite://")
    metadata.create_all(target)
    with target.begin() as connection:
        connection.execute(parent.insert(), [{"id": 2, "name": "Pre-existing"}])
    with pytest.raises(ValueError, match="not empty|must be empty"):
        restore_database(target, metadata, archive_path, require_empty=True)
    with target.connect() as connection:
        names = connection.execute(select(parent.c.name)).scalars().all()
        assert names == ["Pre-existing"]


def test_restore_clear_existing_replaces_target_rows_atomically(tmp_path):
    metadata = MetaData()
    parent, child = _backup_schema(metadata)
    source = create_engine("sqlite://")
    metadata.create_all(source)
    with source.begin() as connection:
        connection.execute(parent.insert(), [{"id": 1, "name": "From backup"}])
    archive_path = tmp_path / "snapshot.zip"
    export_database(source, metadata, archive_path)

    target = create_engine("sqlite://")
    metadata.create_all(target)
    with target.begin() as connection:
        connection.execute(parent.insert(), [{"id": 2, "name": "Must be removed"}])
    restore_database(target, metadata, archive_path, clear_existing=True)
    with target.connect() as connection:
        names = connection.execute(select(parent.c.name)).scalars().all()
        assert names == ["From backup"]


def test_backup_integrity_check_rejects_tampered_table_payload(tmp_path):
    metadata = MetaData()
    parent, child = _backup_schema(metadata)
    source = create_engine("sqlite://")
    metadata.create_all(source)
    with source.begin() as connection:
        connection.execute(parent.insert(), [{"id": 1, "name": "Original"}])
    archive_path = tmp_path / "original.zip"
    export_database(source, metadata, archive_path)

    tampered_path = tmp_path / "tampered.zip"
    with zipfile.ZipFile(archive_path, "r") as original, zipfile.ZipFile(tampered_path, "w", zipfile.ZIP_DEFLATED) as changed:
        for entry in original.infolist():
            data = original.read(entry.filename)
            if entry.filename == "data/backup_parent.jsonl":
                data = data.replace(b"Original", b"Altered!")
            changed.writestr(entry.filename, data)
    with pytest.raises(ValueError, match="integrity verification failed"):
        inspect_backup(tampered_path)


def test_restore_cli_requires_empty_target_opt_in_and_has_verify_only_mode(tmp_path):
    metadata = MetaData()
    parent, child = _backup_schema(metadata)
    source = create_engine("sqlite://")
    metadata.create_all(source)
    archive_path = tmp_path / "cli-backup.zip"
    export_database(source, metadata, archive_path)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT)
    env.pop("DATABASE_URL", None)

    verify = subprocess.run(
        [sys.executable, str(ROOT / "restore_backup.py"), str(archive_path), "--verify-only"],
        capture_output=True, text=True, env=env,
    )
    assert verify.returncode == 0
    assert "No database was changed" in verify.stdout

    refused = subprocess.run(
        [sys.executable, str(ROOT / "restore_backup.py"), str(archive_path)],
        capture_output=True, text=True, env=env,
    )
    assert refused.returncode == 3
    assert "Refusing to restore" in refused.stderr


@pytest.mark.parametrize("path", ["/reports", "/clients/export.csv", "/payments"])
def test_active_financial_views_and_export_enforce_permissions(owner_client, worker_client, path):
    assert owner_client.get(path).status_code == 200
    assert worker_client.get(path).status_code == 403


def test_worker_cannot_record_an_invoice_payment(worker_client):
    assert worker_client.post("/invoices/1/payments", data={"amount": "75", "method": "Cash"}).status_code == 403


@pytest.mark.parametrize("path", [
    "/reports/monthly-close",
    "/reports/monthly-close.csv",
    "/settings/company",
])
def test_retired_reporting_and_configuration_routes_are_unavailable(owner_client, path):
    assert owner_client.get(path).status_code == 404


def test_login_uses_csrf_secure_cookies_and_private_responses(crm, owner_login):
    crm.app.config.update(WTF_CSRF_ENABLED=True, SESSION_COOKIE_SECURE=True)
    client = crm.app.test_client()
    base_url = "https://localhost"
    page = client.get("/login", base_url=base_url)
    assert page.status_code == 200
    assert page.cache_control.no_store and page.cache_control.private
    assert page.headers["X-Content-Type-Options"] == "nosniff"
    assert page.headers["X-Frame-Options"] == "DENY"
    assert page.headers["Strict-Transport-Security"].startswith("max-age=")
    cookie = page.headers["Set-Cookie"]
    assert {"Secure", "HttpOnly", "SameSite=Lax"}.issubset(
        {attribute.strip() for attribute in cookie.split(";")}
    )
    token = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
    assert token is not None

    email, password = owner_login
    credentials = {"email": email, "password": password}
    referer = {"Referer": base_url + "/login"}
    rejected = client.post("/login", base_url=base_url, data=credentials, headers=referer)
    assert rejected.status_code == 400
    assert rejected.cache_control.no_store
    accepted = client.post("/login", base_url=base_url,
                           data={**credentials, "csrf_token": token.group(1)}, headers=referer)
    assert accepted.status_code == 302
    private_page = client.get("/dashboard", base_url=base_url)
    assert private_page.status_code == 200
    assert private_page.cache_control.no_store and private_page.cache_control.private


def test_login_throttles_an_account_using_persisted_attempts(crm, owner_login):
    email, password = owner_login
    client = crm.app.test_client()
    for _ in range(8):
        result = client.post("/login", data={"email": email, "password": "wrong-test-password"},
                             environ_overrides={"REMOTE_ADDR": "192.0.2.10"})
        assert result.status_code == 200

    with crm.app.app_context():
        assert crm.LoginAttempt.query.filter_by(email=email, ip_address="192.0.2.10").count() == 8

    blocked = crm.app.test_client().post("/login", data={"email": email, "password": password},
                                         environ_overrides={"REMOTE_ADDR": "192.0.2.11"})
    assert blocked.status_code == 200
    assert b"Please try again later" in blocked.data
