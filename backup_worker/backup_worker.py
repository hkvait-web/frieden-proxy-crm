"""Encrypted off-site PostgreSQL backups for Railway Cron + S3-compatible buckets.

The job is intentionally short-lived: create dump -> encrypt -> upload -> verify
-> write manifest -> prune old owned objects -> exit. It never runs in the web app.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import logging
import os
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

LOG = logging.getLogger("frieden_proxy_backup_worker")
MAGIC = b"FPB1"
CHUNK_SIZE = 4 * 1024 * 1024


def require_config(env=None):
    env = env or os.environ
    required = ("DATABASE_URL", "BUCKET", "ACCESS_KEY_ID", "SECRET_ACCESS_KEY", "REGION", "ENDPOINT", "BACKUP_ENCRYPTION_KEY")
    missing = [key for key in required if not str(env.get(key, "")).strip()]
    if missing:
        raise ValueError("Missing required backup-worker variables: " + ", ".join(missing))
    endpoint = urlsplit(env["ENDPOINT"].strip())
    if endpoint.scheme != "https" or not endpoint.netloc:
        raise ValueError("ENDPOINT must be an HTTPS S3-compatible bucket endpoint.")
    try:
        key = base64.urlsafe_b64decode(env["BACKUP_ENCRYPTION_KEY"].strip().encode("ascii"))
    except Exception as exc:
        raise ValueError("BACKUP_ENCRYPTION_KEY must be a URL-safe base64-encoded 32-byte key.") from exc
    if len(key) != 32:
        raise ValueError("BACKUP_ENCRYPTION_KEY must decode to exactly 32 bytes.")
    try:
        retention = int(env.get("BACKUP_RETENTION_DAYS", "90"))
    except ValueError as exc:
        raise ValueError("BACKUP_RETENTION_DAYS must be an integer.") from exc
    if not 7 <= retention <= 3650:
        raise ValueError("BACKUP_RETENTION_DAYS must be between 7 and 3650.")
    style = env.get("BACKUP_BUCKET_ADDRESSING_STYLE", "virtual").strip().lower()
    if style not in {"virtual", "path"}:
        raise ValueError("BACKUP_BUCKET_ADDRESSING_STYLE must be 'virtual' or 'path'.")
    prefix = env.get("BACKUP_PREFIX", "frieden-proxy-db/").strip().strip("/") + "/"
    if not re.fullmatch(r"[A-Za-z0-9/_-]+/", prefix) or ".." in prefix:
        raise ValueError("BACKUP_PREFIX may contain only letters, numbers, slash, underscore and hyphen.")
    return {
        "database_url": env["DATABASE_URL"].strip(),
        "bucket": env["BUCKET"].strip(),
        "access_key_id": env["ACCESS_KEY_ID"].strip(),
        "secret_access_key": env["SECRET_ACCESS_KEY"].strip(),
        "region": env["REGION"].strip(),
        "endpoint": env["ENDPOINT"].strip(),
        "encryption_key": key,
        "retention_days": retention,
        "addressing_style": style,
        "prefix": prefix,
    }


def psycopg_connection_url(database_url: str) -> str:
    return database_url.replace("postgresql+psycopg://", "postgresql://", 1)


def parse_database_url(database_url: str):
    parsed = urlsplit(database_url)
    if parsed.scheme not in {"postgres", "postgresql", "postgresql+psycopg"}:
        raise ValueError("DATABASE_URL must be a PostgreSQL connection URL.")
    if not parsed.hostname or not parsed.path.strip("/") or not parsed.username:
        raise ValueError("DATABASE_URL must include host, database name and username.")
    query = parse_qs(parsed.query)
    return {
        "host": parsed.hostname,
        "port": str(parsed.port or 5432),
        "database": unquote(parsed.path.lstrip("/")),
        "username": unquote(parsed.username),
        "password": unquote(parsed.password or ""),
        "sslmode": (query.get("sslmode") or ["require"])[0],
    }


def pgpass_escape(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace(":", "\\:").replace("\n", "").replace("\r", "")


def check_pg_dump_major(binary="pg_dump"):
    result = subprocess.run([binary, "--version"], capture_output=True, text=True, check=True)
    match = re.search(r"\b(\d+)\.(?:\d+|\s)", result.stdout + result.stderr)
    if not match:
        raise RuntimeError("Unable to determine pg_dump major version.")
    return int(match.group(1))


def encrypt_file(source: Path, destination: Path, key: bytes, *, chunk_size=CHUNK_SIZE):
    """Encrypt large dumps in authenticated AES-GCM chunks with a signed footer."""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    import secrets

    digest = hashlib.sha256()
    chain_key = hmac.new(key, b"FRIEDEN-PROXY-BACKUP-FOOTER-v1", hashlib.sha256).digest()
    chain_mac = hmac.new(chain_key, MAGIC, hashlib.sha256)
    total_encrypted = len(MAGIC)
    chunk_count = 0
    total_plain = 0
    with source.open("rb") as src, destination.open("wb") as dst:
        dst.write(MAGIC)
        digest.update(MAGIC)
        while True:
            block = src.read(chunk_size)
            if not block:
                break
            nonce = secrets.token_bytes(12)
            encryptor = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
            encryptor.authenticate_additional_data(chunk_count.to_bytes(8, "big"))
            ciphertext = encryptor.update(block) + encryptor.finalize()
            frame = len(block).to_bytes(4, "big") + nonce + ciphertext + encryptor.tag
            dst.write(frame)
            digest.update(frame)
            chain_mac.update(frame)
            total_encrypted += len(frame)
            total_plain += len(block)
            chunk_count += 1
        footer = b"FPE1" + chunk_count.to_bytes(8, "big") + total_plain.to_bytes(8, "big") + chain_mac.digest()
        dst.write(footer)
        digest.update(footer)
        total_encrypted += len(footer)
        dst.flush()
        os.fsync(dst.fileno())
    return {"sha256": digest.hexdigest(), "size_bytes": total_encrypted,
            "plain_size_bytes": total_plain, "chunks": chunk_count}


def decrypt_file(source: Path, destination: Path, key: bytes, *, max_chunk=CHUNK_SIZE):
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    digest = hashlib.sha256()
    chain_key = hmac.new(key, b"FRIEDEN-PROXY-BACKUP-FOOTER-v1", hashlib.sha256).digest()
    chain_mac = hmac.new(chain_key, MAGIC, hashlib.sha256)
    total_plain = 0
    chunk_count = 0
    footer_seen = False
    with source.open("rb") as src, destination.open("wb") as dst:
        if src.read(4) != MAGIC:
            raise ValueError("Unsupported or invalid encrypted backup format.")
        digest.update(MAGIC)
        while True:
            prefix = src.read(4)
            if not prefix:
                raise ValueError("Encrypted backup is incomplete: authenticated footer is missing.")
            if prefix == b"FPE1":
                footer_tail = src.read(48)
                if len(footer_tail) != 48:
                    raise ValueError("Encrypted backup has a truncated authentication footer.")
                footer_count = int.from_bytes(footer_tail[:8], "big")
                footer_plain_size = int.from_bytes(footer_tail[8:16], "big")
                footer_mac = footer_tail[16:]
                footer = prefix + footer_tail
                digest.update(footer)
                if footer_count != chunk_count or footer_plain_size != total_plain or not hmac.compare_digest(footer_mac, chain_mac.digest()):
                    raise ValueError("Encrypted backup authentication/footer verification failed.")
                if src.read(1):
                    raise ValueError("Encrypted backup contains unexpected trailing bytes.")
                footer_seen = True
                break
            if len(prefix) != 4:
                raise ValueError("Encrypted backup contains a truncated chunk length.")
            plain_length = int.from_bytes(prefix, "big")
            if not 1 <= plain_length <= max_chunk:
                raise ValueError("Encrypted backup contains an invalid chunk length.")
            nonce = src.read(12)
            payload = src.read(plain_length + 16)
            if len(nonce) != 12 or len(payload) != plain_length + 16:
                raise ValueError("Encrypted backup contains a truncated data chunk.")
            ciphertext, tag = payload[:-16], payload[-16:]
            decryptor = Cipher(algorithms.AES(key), modes.GCM(nonce, tag)).decryptor()
            decryptor.authenticate_additional_data(chunk_count.to_bytes(8, "big"))
            plaintext = decryptor.update(ciphertext) + decryptor.finalize()
            if len(plaintext) != plain_length:
                raise ValueError("Encrypted backup chunk size verification failed.")
            frame = prefix + nonce + payload
            dst.write(plaintext)
            digest.update(frame)
            chain_mac.update(frame)
            total_plain += len(plaintext)
            chunk_count += 1
        if not footer_seen:
            raise ValueError("Encrypted backup is incomplete.")
    return {"sha256": digest.hexdigest(), "size_bytes": source.stat().st_size,
            "plain_size_bytes": total_plain, "chunks": chunk_count}


def backup_key(prefix: str, when: dt.datetime) -> str:
    utc = when.astimezone(dt.timezone.utc)
    return f"{prefix}{utc:%Y/%m/%d}/frieden-proxy-{utc:%Y%m%dT%H%M%SZ}.dump.fpb"


def _s3_client(config):
    import boto3
    from botocore.config import Config
    return boto3.client(
        "s3", endpoint_url=config["endpoint"],
        aws_access_key_id=config["access_key_id"],
        aws_secret_access_key=config["secret_access_key"],
        region_name=config["region"],
        config=Config(s3={"addressing_style": config["addressing_style"]},
                      retries={"max_attempts": 5, "mode": "standard"}),
    )


def _verify_remote_object(client, bucket, key, expected_sha256, expected_size):
    response = client.get_object(Bucket=bucket, Key=key)
    digest = hashlib.sha256()
    size = 0
    body = response["Body"]
    try:
        for chunk in iter(lambda: body.read(CHUNK_SIZE), b""):
            digest.update(chunk)
            size += len(chunk)
    finally:
        body.close()
    if size != expected_size or digest.hexdigest() != expected_sha256:
        raise RuntimeError("Off-site backup verification failed after upload.")


def _prune_old_objects(client, bucket, prefix, retention_days, now=None):
    from datetime import timezone
    now = now or dt.datetime.now(timezone.utc)
    cutoff = now - dt.timedelta(days=retention_days)
    paginator = client.get_paginator("list_objects_v2")
    deleted = 0
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        keys = [
            {"Key": item["Key"]} for item in page.get("Contents", [])
            if item.get("LastModified") and item["LastModified"] < cutoff
        ]
        for start in range(0, len(keys), 1000):
            batch = keys[start:start + 1000]
            if batch:
                client.delete_objects(Bucket=bucket, Delete={"Objects": batch, "Quiet": True})
                deleted += len(batch)
    return deleted


def record_backup_event(database_url, *, filename, size_bytes, outcome):
    import psycopg
    with psycopg.connect(psycopg_connection_url(database_url)) as connection:
        connection.execute(
            "INSERT INTO backup_event (actor_user_id, actor_name, backup_type, filename, size_bytes, outcome, created_at) "
            "VALUES (NULL, %s, %s, %s, %s, %s, %s)",
            ("Railway scheduled backup", "offsite_pg_dump", filename[:180], int(size_bytes),
             outcome, dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)),
        )


def run_backup(env=None):
    config = require_config(env)
    import psycopg

    parsed = parse_database_url(config["database_url"])
    pg_major = check_pg_dump_major(os.getenv("PG_DUMP_BIN", "pg_dump"))
    with psycopg.connect(psycopg_connection_url(config["database_url"]), connect_timeout=20) as connection:
        server_version_num = int(connection.execute("SHOW server_version_num").fetchone()[0])
        server_major = server_version_num // 10000
    if pg_major != server_major:
        raise RuntimeError(
            f"pg_dump major version {pg_major} does not match PostgreSQL server major version {server_major}. "
            "Update backup_worker/Dockerfile POSTGRES_MAJOR to match the Railway PostgreSQL service."
        )

    import boto3  # ensure client package is available before creating dump
    del boto3
    now = dt.datetime.now(dt.timezone.utc)
    object_key = backup_key(config["prefix"], now)
    client = _s3_client(config)
    with tempfile.TemporaryDirectory(prefix="fp-db-backup-") as temp_dir:
        temp = Path(temp_dir)
        dump_path = temp / "database.dump"
        encrypted_path = temp / "database.dump.fpb"
        pgpass_path = temp / ".pgpass"
        pgpass_line = ":".join(pgpass_escape(parsed[k]) for k in ("host", "port", "database", "username", "password")) + "\n"
        pgpass_path.write_text(pgpass_line, encoding="utf-8")
        os.chmod(pgpass_path, 0o600)
        child_env = os.environ.copy()
        child_env["PGPASSFILE"] = str(pgpass_path)
        child_env["PGSSLMODE"] = parsed["sslmode"]
        command = [
            os.getenv("PG_DUMP_BIN", "pg_dump"), "--no-password",
            "--host", parsed["host"], "--port", parsed["port"],
            "--username", parsed["username"], "--dbname", parsed["database"],
            "--format=custom", "--no-owner", "--no-acl", "--compress=6",
            "--file", str(dump_path),
        ]
        try:
            subprocess.run(command, env=child_env, check=True, capture_output=True, text=True, timeout=60 * 60)
        except subprocess.CalledProcessError as exc:
            # Never print command arguments or environment; pg_dump output is sanitized.
            LOG.error("pg_dump failed (exit %s): %s", exc.returncode, (exc.stderr or "")[-1000:])
            raise RuntimeError("PostgreSQL dump failed; see worker logs for sanitized pg_dump output.") from exc
        finally:
            try:
                pgpass_path.unlink(missing_ok=True)
            except OSError:
                LOG.warning("Could not remove temporary pgpass file before temporary directory cleanup.")

        encrypted_meta = encrypt_file(dump_path, encrypted_path, config["encryption_key"])
        object_sha = encrypted_meta["sha256"]
        client.upload_file(str(encrypted_path), config["bucket"], object_key,
                           ExtraArgs={"ContentType": "application/octet-stream"})
        _verify_remote_object(client, config["bucket"], object_key, object_sha, encrypted_meta["size_bytes"])

        checksum_key = object_key + ".sha256"
        manifest_key = object_key + ".json"
        checksum_payload = f"{object_sha}  {Path(object_key).name}\n".encode("utf-8")
        manifest = {
            "format": "frieden-proxy-encrypted-pg-dump",
            "version": 1,
            "created_at": now.isoformat(),
            "object_key": object_key,
            "sha256": object_sha,
            "encrypted_size_bytes": encrypted_meta["size_bytes"],
            "plain_dump_size_bytes": dump_path.stat().st_size,
            "encryption": "AES-256-GCM chunked; BACKUP_ENCRYPTION_KEY required for restore",
            "postgres_major": server_major,
        }
        client.put_object(Bucket=config["bucket"], Key=checksum_key, Body=checksum_payload,
                          ContentType="text/plain; charset=utf-8")
        client.put_object(Bucket=config["bucket"], Key=manifest_key,
                          Body=json.dumps(manifest, indent=2).encode("utf-8"),
                          ContentType="application/json")

    # Record the successful offsite snapshot in the app's owner Backup Centre.
    try:
        record_backup_event(config["database_url"], filename=object_key,
                            size_bytes=encrypted_meta["size_bytes"], outcome="success")
    except Exception:
        LOG.exception("Backup uploaded and verified, but could not record the event in the CRM database.")

    deleted = _prune_old_objects(client, config["bucket"], config["prefix"], config["retention_days"], now=now)
    LOG.info("Off-site encrypted backup verified: %s (%s bytes); pruned %s expired objects.",
             object_key, encrypted_meta["size_bytes"], deleted)
    return manifest


def main():
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
    try:
        run_backup()
        return 0
    except Exception as exc:
        LOG.exception("Scheduled backup failed: %s", str(exc)[:500])
        raw_database_url = os.getenv("DATABASE_URL", "").strip()
        if raw_database_url:
            try:
                record_backup_event(raw_database_url, filename="scheduled-backup-failed",
                                    size_bytes=0, outcome="failed")
            except Exception:
                LOG.exception("Could not record the failed backup in the CRM Backup Centre.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
