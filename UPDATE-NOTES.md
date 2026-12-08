# FRIEDEN PROXY — Six-Module Business Operations Release

This release adds six connected management and operations areas while preserving the user-confirmed stable pre-contrast application baseline and the existing CRM, quotation, invoice, advance-payment, job, AMC, assets and permissions modules.

## Included

- Management intelligence overview: relationship distribution, quotation pipeline, monthly LKR collection trend, receivables, job status, task indicators, low-stock items, purchase-order count, inventory value and project-profitability summaries.
- Inventory and procurement: item catalogue, supplier directory, opening stock, immutable movement ledger, minimum stock warnings, purchase orders, partial receiving and project-linked purchasing.
- Project costing: equipment, labour, transport and other cost entries; stock issues are added as equipment costs automatically; profitability is grouped by currency.
- Central document library: PostgreSQL-backed uploads linked to clients, jobs, quotations, invoices, service contracts and assets; role-scoped listing and downloads.
- Tasks and notifications: assignable tasks, status updates, due reminders, service-visit reminders, invoice alerts, low-stock alerts and AMC expiry notices.
- Employee workload: job/task/service-visit activity counts by active employee.

## Reliability refinements

- Dashboard receipt KPI counts payment records, not currency groups.
- Monthly collections and project profitability remain separated by currency.
- Zero minimum stock does not generate a low-stock alert.
- Purchase orders can be linked to projects, with project-currency validation and project references carried into received stock movements.
- Purchase-order row arrays, item IDs, task customer/project references and project/customer consistency are validated.
- Non-management document uploaders must link a file to an assigned job.
- Document-list queries defer loading binary attachments until download.
- Personal reminders include assigned service visits.
- Dashboard displays inventory value at average cost by currency.

## Preserved behaviour

- No automated email sending; PDF documents remain download-only in this release.
- Existing customer PO behaviour, quotation status semantics, advance receipt backfill and Platform Owner account controls remain in place.
- The confirmed pre-contrast visual baseline remains unchanged.

## Database

Nine new additive tables are created at startup. No existing tables are altered by the six new modules. The existing advance-receipt migration remains idempotent. Keep the current Railway PostgreSQL service and volume.


## Developer Control & Demo Data Cleanup

- Added an owner-only Developer Control page. The navigation entry and all associated GET/POST routes are restricted to `role == owner`.
- Selective deletion supports companies, quotation revision families, invoices and their receipts, individual payments, projects/jobs, AMC contracts and visits, assets, inventory items, suppliers, purchase orders, documents and tasks.
- Full operational-data reset deletes the module records in foreign-key-safe order, retains the Platform Owner and (by default) other workspace accounts, and offers an explicit option to remove non-owner demo accounts.
- Destructive actions require the current Platform Owner password, exact typed confirmation and a reason. Each action writes to the persistent Developer Audit Log.
- `developer_audit_log` is added through `db.create_all()`; no manual SQL, new environment variable or new dependency is required.
- Back up Railway PostgreSQL before any cleanup. Full reset and selective deletions are permanent.


# FRIEDEN PROXY — Phase 1 Production Readiness Update

## Security

- Client-requested removal of TOTP two-factor authentication, authenticator enrolment, recovery codes and MFA reset workflows. All roles now sign in with email and password only. Legacy TOTP database columns are neutralised on startup and are not used by the application.
- Retained login-failure throttling, owner-visible authentication events, strict production HTTPS session-cookie configuration, secure HttpOnly/SameSite cookies, no-store login responses, proxy-derived IP recording and eight-hour idle timeout.

## Backups

- Owner logical ZIP export remains available and includes database rows and document bytes with checksummed manifest.
- Added a separate `backup_worker/` Railway Cron service: PostgreSQL `pg_dump`, chunked AES-256-GCM encryption with per-chunk authenticated order and a final authenticated footer, private S3-compatible Bucket upload, remote checksum read-back verification, manifest/checksum sidecars, 90-day default retention and Backup Centre event recording.
- The worker is optional and is **not active** until the owner creates a second Railway service with Root Directory `/backup_worker`, a private Bucket, credential variable references, a permanent `BACKUP_ENCRYPTION_KEY`, matching PostgreSQL client major version and a Cron schedule. See `backup_worker/README.md`.
- Added a CLI-only off-site restore utility. It verifies/decrypts first and refuses to restore into a non-empty target database.

## Finance, settings and monitoring

- Added a one-time `company-document-snapshots-v1` migration and `company_snapshot_json` columns on quotations/invoices. New documents freeze the issuer identity, bank defaults, terms, warranty/validity defaults, signatory and footer; revisions inherit the original snapshot. Legacy records lacking snapshots are backfilled once from current company settings.
- Existing financial audit, payment reversal and monthly-close controls retained. Advance receipts created at invoice time remain in the financial audit and payment ledger.
- Backup Centre now documents platform snapshots, PITR, encrypted off-site worker setup, and both restore methods. Monitoring includes off-site backup event rows.

## Important configuration

- Main web service: `APP_ENV=production`, strong stable `SECRET_KEY`, persistent `DATABASE_URL`, and `COOKIE_SECURE=true`.
- Optional backup service variables: `DATABASE_URL`, Railway Bucket references `BUCKET`, `ACCESS_KEY_ID`, `SECRET_ACCESS_KEY`, `REGION`, `ENDPOINT`, generated `BACKUP_ENCRYPTION_KEY`, `BACKUP_RETENTION_DAYS=90`, `BACKUP_PREFIX=frieden-proxy-db/`, `BACKUP_BUCKET_ADDRESSING_STYLE=virtual`.
- Suggested Railway Cron: `30 20 * * *` (02:00 Asia/Colombo). Cron time is UTC and each execution must exit after completion.

## Verification

- See `AUDIT-REPORT.md` for the exact automated result and remaining live-deployment limitations.

## Phase 1 production readiness release — final package (2026-12-04)

- Retains the confirmed pre-contrast warm champagne/espresso UI and subsequent AMC/overview layout stabilization. The contrast-only CSS/base-template rollback is preserved; no contrast overlay or colour overrides are reintroduced.
- Adds production security controls, authentication throttling, secure-cookie enforcement and owner-visible security events.
- Adds checksummed owner logical backups, CLI-only logical restore, company settings and document snapshots, financial audit controls, monthly close, system monitoring and an optional encrypted Railway Cron backup worker for private S3-compatible Bucket storage.
- The optional off-site worker is not activated by the web application deploy. It requires its own Railway service, private Bucket, secret variable references, dedicated encryption key, PostgreSQL client major-version match and Cron schedule.
- Deployment keeps the existing Railway app/database/volume/domain and environment variables. Take a database backup before replacing GitHub files; keep the existing `SECRET_KEY` unchanged and keep `COOKIE_SECURE=true` in production.
- See `backup_worker/README.md` and `AUDIT-REPORT.md` for worker setup, recovery steps and the exact local verification limits.


## Phase 1 maintenance layout and navigation update — 4 December 2026

- Hardened Company Settings form grids, controls, long helper text and action row against panel overflow.
- Added responsive panel and horizontally scrollable table handling for Financial Audit, Backup & Restore, System Monitoring and Security Activity.
- Added wrapping rules for long database table names, audit details, user-agent strings, filenames and restore instructions.
- Preserved the sidebar scroll position when navigating between menu pages; if the active link is outside the visible sidebar area, only the sidebar is adjusted to reveal it.
- Bumped CSS and JavaScript cache versions. No database schema, records, authentication, backup, restore or business logic was changed.
- Regression suite: 132 tests passing.
