# FRIEDEN PROXY CRM — Two-factor authentication removal

## Client-requested change

Two-factor authentication has been removed from the application. All user roles now sign in using their email address and password only.

## Removed application features

- Mandatory authenticator setup for Platform Owner and Management accounts.
- Optional authenticator setup for other roles.
- Authenticator challenge during login.
- Recovery-code generation and verification.
- Account security page controls for enabling/disabling 2FA.
- Owner tools for resetting staff authenticators.
- MFA-only routes and templates.

## Database compatibility and data handling

The application no longer maps, reads, or uses TOTP fields. On startup, the compatibility migration clears any existing authenticator secrets and recovery hashes and resets the legacy enabled/counter values. The old database columns are intentionally left in place rather than dropped, to avoid a destructive schema change. The Backup Worker Dockerfile is also aligned to PostgreSQL 18, preserving the fix applied to the live Railway setup. User accounts, password hashes, client records, financial records, permissions, and audit history are not deleted by this change.

## Retained security controls

- Password hashing using Werkzeug.
- Login-failure throttling.
- Secure, HttpOnly, SameSite session cookies.
- HTTPS-only secure cookies in production.
- Eight-hour idle-session expiry.
- Forced password change for accounts marked as requiring it.
- Owner-visible sign-in/security activity history.
- CSRF protection and existing role/permission checks.

Because the client requested password-only sign-in, users should use unique, strong passwords. Temporary passwords should be shared privately and changed at first sign-in.

## Deployment

1. Take a fresh Railway PostgreSQL backup.
2. Replace the existing GitHub repository-root files with the contents of the `client_relationship_manager` folder in this ZIP.
3. Commit and allow Railway to deploy.
4. Check deployment logs for successful startup and the legacy 2FA neutralisation migration.
5. Sign in as Platform Owner and Management. Login should proceed directly to the dashboard after the password is accepted, with no authenticator prompt.
6. Verify the existing accounts, clients, quotations, invoices, receipts, jobs, permissions, backup centre and security activity page.

Do not recreate the Railway PostgreSQL service, volume, Bucket, or application service.
