# FRIEDEN PROXY – encrypted scheduled PostgreSQL backup worker

This is a separate, short-lived Railway Cron service. It does **not** run inside the Flask web service. It uses `pg_dump`, encrypts the dump in authenticated AES-256-GCM chunks, uploads it to a private S3-compatible Railway Bucket, downloads/verifies the uploaded object checksum, writes a manifest, applies retention, records a successful run in the ERP backup event table and exits.

## Before deploying

1. Create a **private Railway Bucket** in the same Railway project (preferably the same region as the database). Keep this bucket dedicated to FRIEDEN PROXY database backups.
2. Check the database major version with `SHOW server_version;` using a SQL client connected to the Railway PostgreSQL service.
3. If it is not PostgreSQL 18, edit the first line in `Dockerfile` from `ARG POSTGRES_MAJOR=18` to the actual server major. The worker checks that `pg_dump` and server major versions match and fails safely if they do not.
4. Generate a long-term encryption key locally:

   ```bash
   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```

   Store this key in a password manager and Railway worker variables as `BACKUP_ENCRYPTION_KEY`. **Do not rotate or lose this key** unless you have exported and verified all backup recovery needs. The key is never stored in the backup bucket or GitHub.

## Railway deployment

1. In the existing GitHub repository, deploy a **new service** from the same repository.
2. Set its **Root Directory** to `/backup_worker` so Railway uses `backup_worker/Dockerfile`.
3. Add the variables below. Use Railway Variable References for the database and bucket credentials; do not paste credentials into GitHub.

| Variable | Value |
|---|---|
| `DATABASE_URL` | Reference to the existing PostgreSQL service's `DATABASE_URL` |
| `BUCKET` | Bucket credential reference `BUCKET` |
| `ACCESS_KEY_ID` | Bucket credential reference `ACCESS_KEY_ID` |
| `SECRET_ACCESS_KEY` | Bucket credential reference `SECRET_ACCESS_KEY` |
| `REGION` | Bucket credential reference `REGION` |
| `ENDPOINT` | Bucket credential reference `ENDPOINT` |
| `BACKUP_ENCRYPTION_KEY` | Generated key above |
| `BACKUP_RETENTION_DAYS` | `90` |
| `BACKUP_PREFIX` | `frieden-proxy-db/` |
| `BACKUP_BUCKET_ADDRESSING_STYLE` | `virtual` (use `path` only if the Bucket Credentials panel specifies path-style URLs) |

The existing Railway service may be named something other than `Postgres` or `Bucket`; select the actual service names in Variable References.

4. In the backup worker's Settings, set **Cron Schedule** to:

   ```text
   30 20 * * *
   ```

   Railway schedules Cron Jobs in UTC. This is 02:00 Asia/Colombo on the following local date. Railway requires each Cron execution to finish and exit; if an earlier run is still active at the next scheduled time, the next run is skipped. The worker exits after success or failure.
5. Deploy the worker and use Railway's **Run Now** / cron run control for the first manual test. Confirm a successful run in its logs, inspect the private bucket for the `.dump.fpb`, `.sha256`, and `.json` objects, and confirm the `backup_event` table records the outcome after applying the application migrations.

## Restore an off-site backup

Download the encrypted `.dump.fpb` object from the private bucket and copy it to a safe recovery environment with a PostgreSQL client matching the source major version. Set:

- `BACKUP_ENCRYPTION_KEY` to the original key.
- `DATABASE_URL` to a **separate empty recovery PostgreSQL database**, never the production database during a drill.

Verify/decrypt first:

```bash
python restore_offsite_backup.py path/to/frieden-proxy-YYYYMMDDTHHMMSSZ.dump.fpb --verify-only
```

Restore only after verifying the target database is empty and confirming the destructive action:

```bash
python restore_offsite_backup.py path/to/frieden-proxy-YYYYMMDDTHHMMSSZ.dump.fpb --restore-into-empty-target
```

The script refuses a non-empty database. It never offers a web restore route. Keep the encryption key and SQL recovery instructions offline and access-controlled.

## Backup layers

Use this worker together with Railway's own scheduled volume backups and, if available/affordable, PostgreSQL PITR. The worker's encrypted logical dump is a separate offsite recovery layer. Storage and platform feature pricing/availability can change; check current Railway plan and bucket charges before enabling.
