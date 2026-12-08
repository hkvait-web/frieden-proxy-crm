# FRIEDEN PROXY Six-Module Release — Source Audit

## Result

The current release is based on the user-confirmed stable pre-contrast rollback + advance-payment build. The six new operational modules have been added without replacing the existing CRM, quotation, invoice, payment, technical job, AMC, asset, account-control or visual-baseline work.

## Six modules reviewed

1. Management intelligence dashboard.
2. Inventory, suppliers, stock movements and purchase orders.
3. Project costs and profitability.
4. Central document library.
5. Tasks and in-app notifications.
6. Employee workload and performance reporting.

## Correctness and reliability changes made during audit

- Dashboard's "receipts recorded this month" KPI counts payment records, rather than counting distinct currencies.
- Monthly collection chart reports LKR separately; other currencies are listed separately and are not mixed.
- Stock with a zero minimum-stock threshold does not generate a false low-stock warning.
- Purchase orders can be linked to projects, validate currency against the linked project's quotation, and retain that project reference on stock receipt movements.
- Purchase-order line arrays and item IDs are validated before creating records.
- Task creation validates customer and project references and checks that the selected project belongs to the selected customer.
- Non-management document uploaders must link files to a job assigned to them.
- Document-list queries defer the database binary file payload until the file is downloaded, avoiding needless loading of large attachments for the listing page.
- Assigned employees receive personal due/overdue reminders for service visits as well as tasks.
- The management dashboard displays inventory value by currency at the current average unit cost.

## Automated checks

- **86 automated tests passed** (`PYTHONPATH=. pytest -q`).
- **32/32 Jinja templates compiled** with the application `category_label` filter registered.
- **73 Flask route declarations reviewed**; no unguarded route was found other than the public index, login and health endpoints.
- **20 named `url_for` endpoint references scanned**; no missing function endpoint was found. Flask's built-in `static` endpoint is excluded from the function scan.
- Python source compilation passed (`python -m compileall`).
- JavaScript syntax check passed (`node --check static/app.js`).
- CSS parsed with zero syntax errors.
- No new Python dependency or environment variable was introduced.

## What was not verified

The authoring environment does not have Flask / Flask-SQLAlchemy installed and does not have Docker. Therefore a live Flask app startup, SQLAlchemy mapper initialization against PostgreSQL, local Docker image build, Railway deploy, or live database migration/transaction test could not be performed here. Those checks must be completed after deployment using the existing Railway test environment.

## Data and deployment safety

- Nine additive tables are introduced: supplier, inventory_item, purchase_order, purchase_order_item, stock_movement, project_cost, document_record, work_task and notification.
- The app calls `db.create_all()` at startup to create missing tables. No existing table column or existing client/quotation/invoice/payment/job/AMC/user row is modified by these six modules.
- The existing versioned advance-receipt backfill remains intact and idempotent.
- Document files are stored as database binary content (16 MB maximum per file). This survives container replacement but consumes PostgreSQL storage; back up the database and monitor storage usage.
- The existing Railway PostgreSQL service and volume must be kept. Take a backup before deploying.

## Operational scope notes

- Notifications are in-app only. Due reminders are generated when a user opens the Notifications page; there is no background scheduler, push notification or email delivery in this release.
- Employee workload metrics count jobs, tasks and service visits; they are activity indicators, not performance ratings.
- Project profitability uses accepted project value and recorded costs; it excludes unrecorded overhead, tax and expenses.
- An inventory receipt adds stock; it does not count as a job cost until stock is issued to a linked project. Stock issue creates the Equipment project-cost record.
- Automated employee mailbox sending remains deferred. Quotations/invoices are generated as PDFs for manual download and sending.


## Developer Control / Data Cleanup audit

- Added `DeveloperAuditLog` model/table. Existing startup `db.create_all()` creates it automatically.
- All three Developer Control routes are decorated with `@owner_required`; the navigation link is rendered only for `current_user.role == 'owner'`.
- Selective delete handlers cover company, quotation family, invoice, payment, project, service contract, service visit, asset, inventory item, supplier, purchase order, document and company task records.
- Full reset model order deletes child/ledger tables before parent records and never includes `User`, `AppMigration` or `DeveloperAuditLog`. Optional non-owner account deletion runs only after operational records and permission-history references have been removed.
- Full reset and selective delete require password verification, typed confirmation, audit reason and CSRF token.
- Selective client/job/quotation deletion detaches retained purchasing/stock or downstream invoice/job links as described in the UI.
- The update was source-audited; a live PostgreSQL destructive-operation test remains required before production use. Always take a Railway backup before using the cleanup feature.


# Phase 1 — Production Readiness Audit

## Scope

- Production security: strict HTTPS-only session-cookie configuration, Secure/HttpOnly/SameSite settings, no-store login responses, login-failure throttling and sanitized auth/system events. Two-factor authentication has since been removed at the client's request.
- Financial controls: payment reversals preserve original receipts, invoice balances/status are recalculated from non-reversed receipts, financial events are logged, monthly close and CSV exports remain available.
- Company configuration: singleton settings for issuer identity/bank/document defaults; quotations/invoices save issuer snapshots; existing snapshot-less records are backfilled once via `company-document-snapshots-v1`.
- Backup and recovery: logical ZIP backup integrity hardening, offline restore checks, optional encrypted S3-compatible Railway Cron worker and CLI restore utility.
- Owner monitoring: PostgreSQL health/size, counts, document storage, auth failures, finance activity, errors and backup events.

## Additional checks and hardening

- Replaced reliance on request-supplied `X-Real-IP` with ProxyFix-derived `request.remote_addr` for auth-event IP logging.
- Production application startup refuses `COOKIE_SECURE` unless set to `true`.
- Login responses are marked `Cache-Control: no-store, private`.
- Encrypted off-site backup chunks are AES-256-GCM authenticated, sequentially bound through additional authenticated data, and protected by an authenticated completion footer to detect truncation, reordering and footer tampering.
- Off-site upload is re-read from the private object store and SHA-256 checked before a success event is recorded.
- Off-site worker verifies `pg_dump` major version against the live PostgreSQL server and fails safely if they differ.
- Logical backup manifest validation rejects malformed records, duplicate/unsafe table entries, invalid row counts and malformed checksums.
- Restore commands are CLI-only and require explicit restore mode; the off-site restore refuses a non-empty target database.

## Automated verification

- **128 automated tests passed** (`pytest -q`) after the 2FA removal update.
- Historical TOTP RFC and replay tests belonged to the previous MFA-enabled release; MFA is removed in this maintenance update.
- Logical backup/restore round-trip, tamper detection and destructive-confirmation gate tests passed.
- Off-site backup configuration, URL parsing, `.pgpass` escaping, UTC object key, multi-chunk encryption/decryption, truncation/tamper rejection and restore guard tests passed.
- Monthly-close timezone and date validation tests passed.
- Company snapshot migration and PDF builder wiring tests passed.
- Production cookie, no-store response and auth IP source checks passed.
- All 32 HTML/Jinja templates compile; Python compilation and JavaScript syntax checks pass.

## Not verified in this environment

- Flask and Flask-SQLAlchemy are not installed in this build environment, so no complete Flask app startup, ORM mapper/database integration, real PostgreSQL migration, login route integration or live report rendering was executed.
- Docker is not installed; the backup-worker Docker image was source-reviewed but not built locally.
- No live Railway Cron execution, Railway Bucket upload, real `pg_dump`/`pg_restore`, object-retention run, production backup restore drill or Railway deployment was performed.
- Before enabling the optional worker, check the live Railway PostgreSQL major version and set `POSTGRES_MAJOR` in `backup_worker/Dockerfile` to exactly match it. Then run one manual backup, verify the private Bucket objects, and perform a restore drill into a separate empty database.

## Deployment notes

- Existing web app variables remain; production must have `COOKIE_SECURE=true`.
- New quotation/invoice snapshot columns are added with a forward-only migration. Legacy records without snapshots receive one current-settings snapshot once. For a legacy document that used issuer details no longer present in Company Settings, preserve its prior PDF because the older database did not store those historic details.
- Optional scheduled off-site backup worker is a second Railway service with Root Directory `/backup_worker`; its secrets belong only in Railway variables and must never be committed to GitHub.
- The off-site `BACKUP_ENCRYPTION_KEY` must be retained separately and securely; without it the encrypted pg_dump backup cannot be decrypted.

## Phase 1 release-package verification (2026-12-04)

This section supersedes the template count in the original Phase 1 test summary above. The final Phase 1 package was rechecked from the exact release tree.

- **128 automated tests passed** (`PYTHONPATH=. pytest -q`).
- **43/43 HTML/Jinja templates compiled** with the application `category_label` filter registered.
- **92 Flask route declarations reviewed.** The six routes without an explicit authentication decorator are the public health/root/login endpoints. All remaining routes have explicit login, role, permission or owner decorators. In particular, the job progress route has a role guard and checks project visibility.
- Python `compileall` passed for the main application, helpers, CLI restore utility and backup worker.
- `node --check static/app.js` passed.
- The stable pre-contrast CSS parsed with zero top-level syntax errors; the stylesheet cache version and existing layout-stabilization rules were retained.
- `restore_offsite_backup.py --help` executed successfully.
- ZIP package integrity checked after archive creation.

### Phase 1 limits still requiring deployment verification

- Flask and Flask-SQLAlchemy are not installed in this authoring environment; no full Flask process startup or live ORM mapper test was run.
- Docker is not installed; the optional backup-worker Docker image was source-reviewed but not built locally.
- No live Railway PostgreSQL migration,  Railway Bucket upload, Cron run, `pg_dump`/`pg_restore`, or production restore drill was performed.
- Enable the optional off-site worker only after checking the live database server major version and matching `POSTGRES_MAJOR` in `backup_worker/Dockerfile`. Run a manual backup and restore drill against a separate empty recovery database before relying on it.
