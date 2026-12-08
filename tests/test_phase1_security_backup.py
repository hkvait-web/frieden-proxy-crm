from __future__ import annotations

import json
import os
import subprocess
import sys
import zipfile
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import (
    Column, ForeignKey, Integer, LargeBinary, MetaData, Numeric, String,
    Table, create_engine, select,
)

from backup_utils import export_database, inspect_backup, restore_database
from operations import month_period_bounds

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


def test_monthly_close_bounds_follow_colombo_local_calendar():
    start, end, start_utc, next_utc = month_period_bounds(2026, 12, "Asia/Colombo")
    assert start == date(2026, 12, 1)
    assert end == date(2026, 12, 31)
    assert start_utc == datetime(2026, 11, 30, 18, 30)
    assert next_utc == datetime(2026, 12, 31, 18, 30)


def test_monthly_close_bounds_handle_leap_february_and_utc():
    start, end, start_utc, next_utc = month_period_bounds(2024, 2, "UTC")
    assert (start, end) == (date(2024, 2, 1), date(2024, 2, 29))
    assert start_utc == datetime(2024, 2, 1, 0, 0)
    assert next_utc == datetime(2024, 3, 1, 0, 0)


@pytest.mark.parametrize("year,month", [(1999, 12), (2201, 1), (2026, 0), (2026, 13), (True, 1), (2026, False)])
def test_monthly_close_bounds_reject_invalid_periods(year, month):
    with pytest.raises(ValueError):
        month_period_bounds(year, month)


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


def test_restore_cli_requires_destructive_confirmation_and_has_verify_only_mode(tmp_path):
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


def test_phase1_password_only_login_and_security_controls_are_guarded():
    source = (ROOT / "app.py").read_text(encoding="utf-8")
    assert 'if is_production and len(secret_key) < 32:' in source
    assert 'if is_production and not raw_database_url:' in source
    assert 'if is_production and database_url.startswith("sqlite:"):' in source
    assert 'return _complete_login(user, next_target=next_target)' in source
    assert '/login/two-factor' not in source
    assert 'totp_enabled' not in source.split("class User(UserMixin, db.Model):", 1)[1].split("class LoginAttempt", 1)[0]
    assert 'email_failures >= 8 or ip_failures >= 30' in source
    assert '"X-Content-Type-Options"' in source
    assert '"X-Frame-Options"' in source
    assert '"Strict-Transport-Security"' in source


def test_financial_controls_and_company_configuration_are_registered():
    source = (ROOT / "app.py").read_text(encoding="utf-8")
    assert '@app.route("/settings/company", methods=["GET", "POST"], endpoint="company_settings")' in source
    assert '@permission_required("finance.audit.view")' in source
    assert '@permission_required("finance.payment.reverse")' in source
    assert 'record_financial_audit(current_user, "payment_reversed", "payment"' in source
    assert 'record_financial_audit(current_user, "payment_recorded", "payment", advance_receipt.id' in source


def test_monthly_close_page_and_csv_are_permission_guarded():
    source = (ROOT / "app.py").read_text(encoding="utf-8")
    assert '@app.route("/reports/monthly-close")' in source
    assert '@permission_required("reports.view")' in source
    assert '@app.route("/reports/monthly-close.csv")' in source
    assert '@permission_required("reports.export")' in source


def test_backup_and_system_monitor_pages_are_platform_owner_only():
    source = (ROOT / "app.py").read_text(encoding="utf-8")
    backup_block = source.split('def backup_center():', 1)[0].rsplit('@app.route', 1)[-1]
    monitor_block = source.split('def system_monitor():', 1)[0].rsplit('@app.route', 1)[-1]
    assert '@owner_required' in backup_block
    assert '@owner_required' in monitor_block
    assert 'CREATE FRIEDEN PROXY BACKUP' in source
    assert '--confirm-destroy-target' in (ROOT / "restore_backup.py").read_text(encoding="utf-8")


def test_system_monitor_template_displays_security_financial_and_document_metrics():
    template = (ROOT / "templates" / "system_monitor.html").read_text(encoding="utf-8")
    for token in ("auth_failures_24h", "financial_events_30d", "document_bytes", "uptime_seconds"):
        assert token in template


def test_backup_center_explains_railway_snapshot_retention_and_offsite_copy():
    template = (ROOT / "templates" / "backup_center.html").read_text(encoding="utf-8")
    for token in ("6 days", "about 1 month", "about 3 months", "offsite copy", "separate recovery database"):
        assert token in template


def test_financial_audit_can_filter_quotation_and_advance_payment_events():
    template = (ROOT / "templates" / "financial_audit.html").read_text(encoding="utf-8")
    assert "quotation_created" in template
    assert "quotation_customer_status_changed" in template
    assert "payment_recorded" in template
