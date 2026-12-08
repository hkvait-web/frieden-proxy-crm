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
