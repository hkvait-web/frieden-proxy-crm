# FRIEDEN PROXY CRM — Developer Control & Demo Data Cleanup

## Who can access it?

Only the **Platform Owner** (`role = owner`) can see the Developer Control navigation entry or access its routes. Management, Technical Team and Worker accounts receive HTTP 403 if they try to open the routes directly.

## Before deleting anything

1. Open Railway and take a PostgreSQL backup/snapshot.
2. Sign in using the Platform Owner account.
3. Open **Developer → Developer control**.
4. Review the record counts and search for the exact test record.

Every deletion requires:

- The current Platform Owner password.
- The exact selected company name, quotation/invoice reference, receipt number, job reference or record label.
- A reason, which is saved in the Developer Audit Log.

## Selective cleanup

Use **Delete a selected record** for specific demo records. The list searches the latest 100 records per type and the search box can find older records.

| Selected record | What happens |
|---|---|
| Company | Removes its client profile, meetings, quotations/revisions, invoices and receipts, jobs, AMC contracts/visits, assets, linked customer documents, and related tasks. Existing stock/purchase ledger movements are retained but detached from the deleted project. |
| Quotation | Removes the selected quotation and all its revisions, items, status history and email logs. Any separately issued invoice or job is retained and unlinked from that quotation. |
| Invoice | Removes the invoice, its line items, status history and all advance/later payment receipts. Documents in the library are retained but unlinked. |
| Payment receipt | Removes the receipt and recalculates the linked invoice balance and payment status. Removing an Advance receipt also reduces the invoice's advance-payment field. |
| Job/project | Removes job tasks, progress updates and project costs. Existing stock movements, purchase orders, assets, service contracts, general tasks and documents are retained but detached from that job. |
| Service/AMC contract | Removes its scheduled/completed service visits and unlinks covered assets/documents. |
| Service visit | Removes only that visit record. |
| Asset/device | Removes the asset and unlinks service visits/documents that referred to it. |
| Inventory item | Removes its stock movements and purchase-order lines. Use only for demo/test items because its stock ledger history is removed. |
| Supplier | Removes its purchase orders; received stock movements remain but are unlinked from the supplier/PO. |
| Purchase order | Removes the PO and PO lines. Received stock movements remain as physical stock ledger records but are unlinked from the PO. |
| Document | Permanently removes the selected stored file. |
| Company task | Permanently removes the selected task. |

## Full pre-handover reset

Use **Clear all operational demo data** only when you intend to empty all business modules. This removes all companies, meetings, quotations, invoices, receipts, jobs, job tasks, progress updates, project costs, AMC contracts/visits, assets, suppliers, inventory items, purchase orders, stock movements, stored documents, company tasks and notifications.

The full reset always preserves:

- The Platform Owner account (including the account currently signed in).
- Database tables/schema and `AppMigration` records.
- The Developer Audit Log.

Other workspace user accounts are preserved by default. The optional checkbox permanently deletes all non-owner workspace accounts and their permission history as well.

The reset requires the exact phrase:

`RESET ALL OPERATIONAL DATA`

It also requires the Platform Owner password and a reason. All reset counts are stored in the Developer Audit Log.

## Important

- Deletion is permanent. Always back up PostgreSQL first.
- Do not use full reset after real client business data has been entered.
- Full reset does not delete security login-attempt records or application migration settings.
- No new Railway environment variables or dependencies are required. The new `developer_audit_log` table is created automatically when the application starts.
