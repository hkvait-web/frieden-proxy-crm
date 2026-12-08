# Advance Payment Ledger Correction

## What changed

- Advances entered during invoice creation are persisted as `Payment` records with `payment_type='Advance'`, a generated receipt reference, payment date, method and optional deposit reference.
- The invoice creation confirmation now states the Advance receipt number and confirms that it was added to the Payments ledger.
- The Payments page shows total receipts, advance receipts and later payments separately for each currency, using the current search/date/method/type filters.
- A receipt-type filter allows staff to view only Advance receipts or only later payments.
- A one-time, versioned startup migration backfills legacy invoices whose `advance_payment` amount was saved before the corresponding payment-ledger receipt existed.
- Backfilled receipts use the invoice date because older records did not store a separate advance date; method/reference are explicitly marked as unavailable. The invoice balance is not modified by the backfill, because the advance was already deducted when the invoice was created.
- The migration skips invoices that already have an `Advance` payment and records its migration key, preventing repeat imports on later Railway restarts.

## Verification

- 59 automated tests pass.
- All 25 Jinja templates compile.
- Python syntax checks pass.
- No new dependencies, environment variables or manual SQL steps are required.

## Deployment

Back up the existing Railway PostgreSQL database, replace the repository contents with this release, and commit to `main`. Keep the existing Railway project, database, volume and environment variables. After deployment, check the Payments page and filter by `Advance receipts`.

A live Railway/PostgreSQL migration test was not available in the build workspace; verify the deployment log and test using a non-production invoice before relying on it for live accounting.
