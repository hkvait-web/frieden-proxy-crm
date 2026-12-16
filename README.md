# Frieden Proxy CRM

Client relationships, quotations, invoices, payments, jobs, quick repair jobs,
inventory and purchasing for Frieden Proxy (Pvt) Ltd.

## What this version adds

- **Quick jobs & repairs** – log walk-in repairs, add charges day by day, record costs and customer payments, print a repair bill. Profit per job is calculated (charges minus costs).
- **Sales & profit** – one page combining invoiced projects and Quick Jobs, with daily and per-job profit.
- **Pending approvals** – a tab listing every quotation waiting for a decision, with Approve and Return buttons. The Platform Owner can approve their own quotations.
- **One-click invoice** – an accepted quotation becomes an issued invoice with one button.
- **New document design** – quotations, invoices, purchase orders and repair bills all use the supplied quotation layout.
- **Purchase orders** – type a new supplier or item right on the form, add as many lines as needed, and download a PDF to send to the supplier.
- **Access control** – the Platform Owner can switch any ability on or off per person (not only add), grouped by area.
- Larger text and a slightly roomier layout.

## Roles

Platform Owner (everything), Management, Technical Team, Worker. Use
**Access control** to tune what each person can do.

## Production configuration

Configure `APP_ENV` for production, set `DATABASE_URL` to persistent PostgreSQL,
and set `SECRET_KEY` to an independent, randomly generated signing secret.
Keep secure cookies enabled and serve the application behind HTTPS.

Confirm repository-triggered deploys are disabled on any existing host before
merging a release branch. The Railway pre-deploy command refuses a migration
unless `APP_APPROVED_RELEASE_SHA` matches Railway's full Git commit SHA.
Gunicorn also refuses unapproved Railway and Render revisions, including when
a service does not use this repository's deployment configuration. The Render
Blueprint disables automatic deployments. An authorized operator sets the
approval variable only for a separately approved rollout.

For an approved manual release, run database changes once using the
application image and the approved migration credentials:

```sh
flask --app app migrate-db
```

For a new, empty environment, the infrastructure operator provisions the first
owner from an authorized terminal:

```sh
flask --app app provision-owner --email owner@example.com --name "Platform Owner"
```

The command prompts for a password without displaying it. Non-interactive
provisioning can use `BOOTSTRAP_OWNER_PASSWORD` through a temporary protected
secret. Remove that secret after use. The command refuses an existing owner or
an email that belongs to an existing account. Existing Platform Owners whose
records predate session revocation are blocked from signing in until an
operator rotates their password:

```sh
flask --app app rotate-owner-password --email owner@example.com
```

The operator enters a unique replacement password at the hidden prompt. The
command rejects the current password and revokes existing sessions. Apply the
same upgrade and owner-password checks to legacy backups before exposing a
restored service. Review access if an installation used the published default.

Create staff accounts under **Users & accounts** and review their permissions
under **Access control**. Verify a backup before restoring it, and use a separate
empty recovery database for either restore CLI. The web process performs no
schema migration at startup.

## Local development

Use an isolated SQLite file or disposable PostgreSQL database.

```sh
pip install -r requirements.txt
flask --app app migrate-db
flask --app app provision-owner --email owner@example.com --name "Local Owner"
python app.py
python -m pytest
```

## Repairs: approval and invoicing flow

1. **Received** - the manager or front desk creates the Quick job (customer name *or* company is required) and assigns a technician.
2. **Repair** - the technical team opens their assigned job, logs the work done and clicks **Send to approval**.
3. **Approval** - the manager reviews it under **Pending approvals > Repair overview**, then approves or returns it with a reason.
4. **Completed** - approved repairs are listed automatically for the manager (Quick jobs page and Repair overview) with a **Create invoice** button.
5. **Invoice** - one click builds an issued invoice from the repair charges; any payment already taken is carried over. Further payments are recorded on the invoice.

## Assignment rules

Managers (and the Platform Owner) can assign any active staff member to jobs, tasks, service visits, clients and repairs.
Workers can never assign anyone, even if granted the ability. Only managers can approve repairs.
