# FRIEDEN PROXY CRM — Developer Control Update

## What's new

- New **Developer Control** area, visible only to the Platform Owner account.
- Selective search and deletion for companies, quotations/revisions, invoices, receipts, payments, jobs/projects, AMC contracts and visits, assets, inventory items, suppliers, purchase orders, stored documents and tasks.
- Safe relationship handling for linked records (e.g. deleting an invoice removes its receipts; deleting a quotation unlinks any issued invoice/job rather than deleting them).
- Full operational-data reset for pre-handover cleanup, with an optional choice to remove all non-owner user accounts. The Platform Owner is always preserved.
- Persistent `DeveloperAuditLog` for all selective deletions and full resets.
- Destructive actions require the current Platform Owner password, exact typed confirmation, CSRF protection and an audit reason.
- Search supports older test records; the selector shows up to 100 matching records per type.
- Stylesheet cache key bumped to `v17` for the new owner-only navigation and page styles.

## Database and configuration

- The `developer_audit_log` table is added automatically by the existing `db.create_all()` startup call.
- No manual SQL, new environment variable, package or dependency is required.
- Existing client, quotation, invoice, payment, job, AMC, stock and user data are not modified unless a Platform Owner explicitly deletes selected records or confirms a full reset.

## Deployment

1. Back up Railway PostgreSQL.
2. Extract the ZIP.
3. Upload the contents of `client_relationship_manager` to the existing private GitHub repository root, replacing existing files.
4. Commit to `main` and let Railway redeploy.
5. Sign in as Platform Owner and open **Developer → Developer control**.

Do not delete or recreate the Railway project, PostgreSQL service, volume, domain or existing environment variables.

## Validation performed

- 92 automated tests passed.
- 33 Jinja templates compiled.
- Python modules compiled.
- Three Developer Control routes verified as Platform Owner-only.
- Operational reset order and owner/system-record preservation checked by tests.
- JavaScript syntax check passed.
- CSS brace balance passed; stylesheet cache key is `v17`.

A live Railway/PostgreSQL destructive-operation test was not performed in this environment. Take a backup and verify in a test workspace before using this on real client records.
