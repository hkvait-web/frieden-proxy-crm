# FRIEDEN PROXY CRM & Business Operations Suite

A private, responsive Flask/PostgreSQL business workspace for FRIEDEN PROXY (PVT) LTD. The application combines client relationship management, quotations, invoices and payments, technical jobs, service/AMC, inventory, project costing, documents, tasks, notifications and employee workload.

## Modules in this release

1. **Management intelligence dashboard**
   - Relationship distribution, quotation pipeline, overdue follow-ups, invoice receivables, collections and technical job status.
   - Six-month LKR collection chart; other currencies are shown separately and are never added together without conversion.
   - Management KPIs for open/overdue tasks, active purchase orders, inventory value at average cost, low-stock items, project profitability and upcoming work.

2. **Inventory and procurement**
   - Stock item catalogue with SKU, category, unit, currency, minimum level and average unit cost.
   - Supplier directory, opening stock, receipts, issues, returns and adjustments.
   - Immutable stock movement history and low-stock warnings.
   - Supplier purchase orders with partial receiving. Purchase orders can be linked to a project/job.
   - Stock issues linked to a project create an Equipment project-cost entry automatically.
   - A minimum stock level of zero means no low-stock threshold is configured.

3. **Project costing and profitability**
   - Record Equipment, Labour, Transport and Other project costs.
   - Inventory issues are added as equipment costs automatically.
   - Compare accepted project value with recorded costs to calculate estimated gross profit and margin.
   - Financial totals remain separated by currency. Profitability excludes tax, overhead and expenses that have not been recorded.

4. **Central document library**
   - Upload PDF, common image formats, Word, Excel, CSV and text documents (maximum 16 MB per file).
   - Link documents to clients, projects, quotations, invoices, service contracts and assets.
   - Document bytes are stored in PostgreSQL so files survive Railway container replacement; list queries defer the binary payload until download.
   - Management can view the company library. Technical/Worker users with delegated document access can access documents linked to jobs assigned to them.

5. **Tasks and in-app notifications**
   - Assign company tasks with category, priority, due date, customer and project links.
   - Employees update their own assigned task status; Management can manage company-wide tasks.
   - Personal in-app alerts cover task due/overdue items, assigned service visits, invoice arrears, low stock and expiring AMC contracts.
   - Assignment and procurement events can notify Management.
   - Due reminders are generated when the employee opens the Notifications page; this release does not run an external background scheduler or send email/push notifications.

6. **Employee workload and performance view**
   - Management can review active/completed jobs, open/completed tasks, upcoming service visits, overdue items and workload counts by employee.
   - Counts describe recorded activity and workload; they are not a rating of employee quality or productivity.

## Existing modules preserved

- Client relationship management: company profiles, contacts, meetings, New Lead / Follow-up / Business Won / At Risk intelligence and category history.
- Quotation management: automatic quotation references, itemised pricing, discounts, internal approval, customer status tracking, revisions and branded PDF downloads.
- Invoice management: invoice creation, accepted quotation import, project reference / customer PO capture, percentage or fixed discounts, advance receipts and balance calculation.
- Payments: payment ledger, advance receipts, partial payments, receipt PDFs, filters and historical advance backfill.
- Technical jobs: accepted quotations create linked project/job records, job allocation, task checklists, progress updates and job sheets.
- Service and AMC: contracts, recurring service visits, visit updates and service scheduling.
- Assets and devices: customer equipment register, serial/model/site details, warranty dates and links to projects/contracts.
- Access control: Platform Owner, Management, Technical Team and Worker presets, plus restricted individual permissions granted by Management.
- Visual identity: preserve the stable pre-contrast rollback theme, champagne/espresso styling, supplied document formats and mobile layout.

## Important business and access rules

- Internal quotation **Approved** is different from customer **Accepted**. Only customer acceptance creates the awarded project and changes the company relationship to Business Won.
- A customer PO number is supplied by the customer; the CRM does not invent one. The CRM generates its own Project ID and Job Sheet reference.
- Invoice Paid / Partially Paid status is based on recorded advance and payment receipts.
- Advance paid during invoice creation is recorded immediately as an `Advance` receipt. A versioned one-time migration imports legacy invoice advances that did not previously have receipt records without changing invoice balances or double-counting them.
- The Platform Owner alone provisions, disables, resets and deletes accounts. Management can grant only the additional permissions in `permissions.py`; it cannot grant Platform Owner or account-administration powers.
- Document visibility is permission-scoped. Non-management users uploading a document must link it to a job assigned to them.
- Individual employee email sending is deferred. Users download quotation/invoice PDFs and send them through their own mailboxes outside the CRM until the mail-server integration is commissioned.

## Deploy on Railway

1. Take a current backup of the existing Railway PostgreSQL database.
2. Keep the current Railway project, app service, PostgreSQL service/volume, domain and environment variables.
3. Extract this release ZIP and open the inner `client_relationship_manager` folder.
4. Replace the contents of the existing private GitHub repository root with the contents of that folder.
5. Commit to `main`; Railway should deploy automatically from GitHub.
6. Inspect Railway deployment logs before opening the application.
7. Test the new modules with non-production records before using live inventory, costing or financial data.

The web app uses `DATABASE_URL`, `SECRET_KEY`, `OWNER_EMAIL`, `OWNER_PASSWORD`, `OWNER_NAME`, `APP_ENV`, `COOKIE_SECURE` and `APP_TIMEZONE`. Keep `COOKIE_SECURE=true` in production. The optional off-site backup worker uses its own service variables and is configured separately; see `backup_worker/README.md`.

## Database behaviour

The operational suite and Phase 1 use additive application tables for inventory/procurement, costs, documents, tasks/notifications, authentication/financial audit, company settings, system/backup events and migration tracking. The app creates missing tables via `db.create_all()` and applies forward-only column additions for existing tables, including frozen company-document snapshots. It does not require manual SQL or a destructive schema migration. The existing advance-receipt backfill remains versioned and idempotent. Always take a backup before deployment; never delete the Railway PostgreSQL volume.

Documents are stored as database binary data (maximum 16 MB per file). This is durable on Railway but increases PostgreSQL storage usage; a dedicated object-storage service may be preferable if the document library grows substantially.

## Local checks

Run from this directory:

```bash
PYTHONPATH=. pytest -q
python -m compileall -q app.py operations.py permissions.py relationship_engine.py
node --check static/app.js
```

See `AUDIT-REPORT.md` and `UPDATE-INSTRUCTIONS.txt` for release-specific checks and deployment steps.




## Phase 1 — Production readiness and business protection

### Security hardening

- Sign-in uses email and password only. Two-factor authentication, authenticator enrolment, recovery codes and MFA reset workflows have been removed at the client's request.
- Login failures remain rate-limited and written to the owner-visible Security Events page. Auth events do not store passwords.
- Production login uses no-store response headers, strict HTTPS-only session-cookie configuration, secure HttpOnly/SameSite cookies and an eight-hour idle timeout.
- The application uses secure, HttpOnly, SameSite=Lax session cookies and eight-hour idle expiry.

### Financial audit and controls

- Financial events are recorded in the append-oriented Financial Audit Log, including quotation state changes, invoice creation/status, advance receipts, later receipts, reversals and company setting changes.
- Payments are corrected by reversal entries with a reason; the original receipt stays visible and invoice status/balance are recalculated from non-reversed receipts.
- Invoice Paid status is derived from recorded payment transactions, not a free-form status field.
- Monthly close reports provide period summaries and CSV export. Currency totals are grouped separately; currencies are not added together without conversion.
- Finance and audit access remains permission-controlled. Platform Owner destructive cleanup is separate from ordinary finance correction workflows.

### Company configuration and document history

- Management can maintain legal/trading name, address, business registration number, phone, email, website, bank details, default currency, quotation validity, warranty/payment terms, invoice terms, signatory and document footer.
- New quotations and invoices store a company-configuration snapshot. Re-downloading a document uses the issuer settings saved with that document rather than silently applying later settings changes.
- During the first snapshot migration, older documents with no saved company snapshot are backfilled once with the current Company Settings values. If an older issued PDF used different issuer details that are no longer in the settings, retain its original downloaded PDF; those former values cannot be reconstructed from the old database record.

### Backup and recovery layers

1. **Owner logical export:** Developer → Backup & Restore downloads a checksummed ZIP of application tables and document bytes. The owner password and typed phrase are required.
2. **Railway volume snapshots:** Enable Daily (6-day retention), Weekly (about 1 month of retention) and Monthly (about 3 months of retention) schedules where available and appropriate for the current Railway plan/workspace.
3. **Railway PostgreSQL PITR:** Consider enabling it where available and affordable; current Railway documentation describes an approximately four-week recovery window after the first base backup is complete.
4. **Optional encrypted off-site Cron worker:** `backup_worker/` contains a separate service that runs `pg_dump`, encrypts the dump with chunked AES-256-GCM, uploads it to a private S3-compatible Railway Bucket, verifies the uploaded object and applies configurable retention (90 days by default). It is not activated by the web-app deployment alone. Follow `backup_worker/README.md` to create the separate Railway service, configure Bucket variable references, set the encryption key and schedule the Cron job.

Restore tools are command-line only. First restore drills must use a separate empty recovery database, never the production database. Keep the logical-backup `SECRET_KEY` and off-site `BACKUP_ENCRYPTION_KEY` in a password manager, separately from the code repository. Perform restore drills periodically; an untested backup is not a verified recovery plan.

### Owner system monitoring

- Developer → System Monitoring shows PostgreSQL connectivity/size, active accounts, table counts, document storage, process uptime, recent authentication failures, financial audit volume, application error events and backup activity.
- Railway deployment/build logs remain in Railway. The web app cannot inspect provider build logs directly.


## Platform Owner Developer Control (pre-handover cleanup)

The latest release adds a private **Developer Control** area visible only to the `owner` role. It is intended for the software developer/Platform Owner to remove demonstration records before client handover. Management, Technical Team and Worker accounts cannot open these routes.

### Selective deletion

The Platform Owner can search and delete individual companies, quotations (including their revision family), invoices (including linked receipts), payment receipts, jobs/projects, service/AMC contracts, service visits, assets/devices, inventory items, suppliers, purchase orders, stored documents and company tasks. Deletions require the current Platform Owner password, an exact record-name/reference confirmation and an audit reason. Related records are either deleted or safely unlinked according to the module relationship rules shown on the screen.

### Full pre-handover reset

The same area includes a **Clear all operational demo data** operation. It removes CRM, quotation, invoice, payment, job, AMC, asset, inventory, procurement, document, task and notification records in foreign-key-safe order. The Platform Owner account is always preserved. Non-owner workspace accounts are preserved unless the separate optional checkbox is selected. App migration records and the Developer Audit Log are retained.

Every deletion is permanent. **Take a Railway PostgreSQL backup before using selective deletion or the full reset.** A new `developer_audit_log` table is created automatically by the app's existing `db.create_all()` startup process; no new environment variable or Python dependency is required.
