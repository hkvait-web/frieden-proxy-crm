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
