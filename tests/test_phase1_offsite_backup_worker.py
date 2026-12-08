from __future__ import annotations

import base64
import datetime as dt
import os
import sys
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]
WORKER_DIR = ROOT / "backup_worker"
sys.path.insert(0, str(WORKER_DIR))
import backup_worker as worker


def valid_env():
    return {
        "DATABASE_URL": "postgresql://backup_user:pass%3Aword@db.example:5432/frieden?sslmode=require",
        "BUCKET": "frieden-backups-abc123",
        "ACCESS_KEY_ID": "test-access-key",
        "SECRET_ACCESS_KEY": "test-secret-key",
        "REGION": "auto",
        "ENDPOINT": "https://storage.example.test",
        "BACKUP_ENCRYPTION_KEY": Fernet.generate_key().decode("ascii"),
        "BACKUP_RETENTION_DAYS": "90",
        "BACKUP_PREFIX": "frieden-proxy-db/",
    }


def test_backup_worker_config_requires_private_storage_and_encryption_key():
    cfg = worker.require_config(valid_env())
    assert cfg["bucket"] == "frieden-backups-abc123"
    assert cfg["retention_days"] == 90
    assert len(cfg["encryption_key"]) == 32


def test_backup_worker_rejects_missing_credentials_and_http_bucket_endpoint():
    env = valid_env(); env.pop("SECRET_ACCESS_KEY")
    with pytest.raises(ValueError, match="SECRET_ACCESS_KEY"):
        worker.require_config(env)
    env = valid_env(); env["ENDPOINT"] = "http://storage.example.test"
    with pytest.raises(ValueError, match="HTTPS"):
        worker.require_config(env)


def test_backup_worker_rejects_weak_or_invalid_retention_and_prefix():
    env = valid_env(); env["BACKUP_RETENTION_DAYS"] = "2"
    with pytest.raises(ValueError, match="between 7 and 3650"):
        worker.require_config(env)
    env = valid_env(); env["BACKUP_PREFIX"] = "../bad/"
    with pytest.raises(ValueError, match="BACKUP_PREFIX"):
        worker.require_config(env)


def test_postgres_url_parsing_and_psycopg_scheme_normalization():
    url = "postgresql+psycopg://backup_user:p%3Aa%3Ass@db.example:5433/frieden?sslmode=verify-full"
    parts = worker.parse_database_url(url)
    assert parts == {
        "host": "db.example", "port": "5433", "database": "frieden",
        "username": "backup_user", "password": "p:a:ss", "sslmode": "verify-full",
    }
    assert worker.psycopg_connection_url(url).startswith("postgresql://")


def test_pgpass_values_escape_colons_and_backslashes():
    assert worker.pgpass_escape(r"abc:def\\ghi") == r"abc\:def\\\\ghi"


def test_backup_key_uses_utc_date_and_timestamp():
    local = dt.datetime(2026, 12, 4, 2, 0, tzinfo=dt.timezone(dt.timedelta(hours=5, minutes=30)))
    assert worker.backup_key("frieden-proxy-db/", local) == "frieden-proxy-db/2026/12/03/frieden-proxy-20261203T203000Z.dump.fpb"


def test_large_backup_file_encrypts_and_decrypts_in_authenticated_chunks(tmp_path):
    key = Fernet.generate_key()
    # More than one chunk verifies framing across chunk boundaries.
    source_bytes = (b"frieden-proxy-backup-" * 300_000)[:5_500_000]
    src = tmp_path / "database.dump"; encrypted = tmp_path / "database.dump.fpb"; restored = tmp_path / "restored.dump"
    src.write_bytes(source_bytes)
    metadata = worker.encrypt_file(src, encrypted, base64.urlsafe_b64decode(key))
    assert metadata["size_bytes"] == encrypted.stat().st_size
    assert metadata["sha256"]
    restored_metadata = worker.decrypt_file(encrypted, restored, base64.urlsafe_b64decode(key))
    assert restored.read_bytes() == source_bytes
    assert restored_metadata["plain_size_bytes"] == len(source_bytes)


def test_encrypted_backup_detects_a_modified_ciphertext(tmp_path):
    key = base64.urlsafe_b64decode(Fernet.generate_key())
    src = tmp_path / "source.dump"; encrypted = tmp_path / "source.fpb"; restored = tmp_path / "restore.dump"
    src.write_bytes(b"sensitive customer and finance data" * 100)
    worker.encrypt_file(src, encrypted, key)
    blob = bytearray(encrypted.read_bytes()); blob[-1] ^= 0x01; encrypted.write_bytes(blob)
    with pytest.raises(Exception):
        worker.decrypt_file(encrypted, restored, key)


def test_railway_backup_worker_is_short_lived_and_does_not_log_database_url():
    source = (WORKER_DIR / "backup_worker.py").read_text(encoding="utf-8")
    assert 'CMD ["python", "backup_worker.py"]' in (WORKER_DIR / "Dockerfile").read_text(encoding="utf-8")
    assert "LOG.info(\"Off-site encrypted backup verified" in source
    assert "DATABASE_URL" in source
    assert "password" not in source.split("LOG.info(\"Off-site encrypted backup verified", 1)[-1]


def test_encrypted_backup_rejects_truncation_and_footer_tampering(tmp_path):
    key = base64.urlsafe_b64decode(Fernet.generate_key())
    source = tmp_path / "source.dump"; encrypted = tmp_path / "source.fpb"; restored = tmp_path / "restore.dump"
    source.write_bytes(b"complete authenticated snapshot" * 50)
    worker.encrypt_file(source, encrypted, key)
    original = encrypted.read_bytes()

    encrypted.write_bytes(original[:-10])
    with pytest.raises(ValueError, match="footer|incomplete|authentication"):
        worker.decrypt_file(encrypted, restored, key)

    changed = bytearray(original); changed[-1] ^= 0x80; encrypted.write_bytes(changed)
    with pytest.raises(ValueError, match="footer|authentication"):
        worker.decrypt_file(encrypted, restored, key)


def test_snapshot_migration_and_document_pdf_builders_are_wired():
    source = (ROOT / "app.py").read_text(encoding="utf-8")
    assert '"company-document-snapshots-v1"' in source
    assert 'Quotation.query.filter(Quotation.company_snapshot_json.is_(None)).update' in source
    assert 'Invoice.query.filter(Invoice.company_snapshot_json.is_(None)).update' in source
    assert 'company_snapshot_json=make_company_document_snapshot()' in source
    assert 'company_snapshot_json=original.company_snapshot_json or make_company_document_snapshot()' in source
    assert 'settings = document_company_settings(quotation)' in source
    assert 'settings = document_company_settings(invoice)' in source


def test_production_cookie_and_authentication_cache_controls_are_strict():
    source = (ROOT / "app.py").read_text(encoding="utf-8")
    assert 'if is_production and cookie_secure_value != "true":' in source
    assert 'SESSION_COOKIE_SECURE"] = cookie_secure_value == "true"' in source
    assert 'private_endpoints = {"login"}' in source
    assert 'login_mfa_setup' not in source
    assert 'response.headers["Cache-Control"] = "no-store, private"' in source
    ip_func = source.split('def _request_ip():', 1)[1].split('\n\ndef record_auth_event', 1)[0]
    assert "return (request.remote_addr or \"unknown\")[:64]" in ip_func
