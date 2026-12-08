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

The app uses the existing `DATABASE_URL`, `SECRET_KEY`, `OWNER_EMAIL`, `OWNER_PASSWORD`, `OWNER_NAME`, `APP_ENV`, `COOKIE_SECURE` and `APP_TIMEZONE` settings. This release adds no new environment variables.

## Database behaviour

The new operational modules use additive tables: `supplier`, `inventory_item`, `purchase_order`, `purchase_order_item`, `stock_movement`, `project_cost`, `document_record`, `work_task` and `notification`. The application creates missing tables through `db.create_all()` at startup. This release does not require manual SQL or a destructive migration and does not alter existing client, quotation, invoice, payment, job, AMC or user records. The existing advance-payment receipt migration remains versioned and idempotent. Always take a backup before deployment; never delete the Railway PostgreSQL volume.

Documents are stored as database binary data (maximum 16 MB per file). This is durable on Railway but increases PostgreSQL storage usage; a dedicated object-storage service may be preferable if the document library grows substantially.

## Local checks

Run from this directory:

```bash
PYTHONPATH=. pytest -q
python -m compileall -q app.py operations.py permissions.py relationship_engine.py
node --check static/app.js
```

See `AUDIT-REPORT.md` and `UPDATE-INSTRUCTIONS.txt` for release-specific checks and deployment steps.
