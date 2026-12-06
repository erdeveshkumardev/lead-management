# Wagorbit LeadCRM — Phase 1 Meta security patch

Based on the supplied `ldmgmt.zip`. This is a source patch, not a deployment. The ZIP contains changed/new files only, with their paths relative to the original `ldmgmt/` project root. It does not contain `.env`, tokens, `node_modules`, generated `dist`, or database data. A unified Git patch is also provided separately.

## What changes

- Shared `/api/v1/webhooks/meta`: verify the existing signature; accept only standard leadgen entries with matching Page IDs, a single active OAuth-connected company and an event timestamp at or after connection. Unmapped/sample/stale events store diagnostic metadata only and never invoke Graph API.
- Record the original tenant and connection generation on receipt; recheck before Graph fetch and before saving. Reject retry after disconnect, reauthorization or tenant status/enablement changes. A unique partial MongoDB index prevents two OAuth tenants claiming the same Page. Existing OAuth connections with a valid connection timestamp remain usable; missing timestamps require reconnect. No new Meta app or changed webhook URL.
- Super Admin list/detail endpoints expose explicit metadata allowlist, not full payloads, names, phone, email, custom answers or raw error strings. Search no longer searches those contact fields. Retry endpoints use the original company token and reject arbitrary access tokens and cross-company targets. The previous `/fetch` action now retries the import into the authorized workspace; it never returns the lead body. The old system-token setting remains masked/storable for compatibility but is not used for lead retrieval; clear it if unnecessary.
- New raw diagnostics have TTL (7 days unmapped, 30 days authorized); no duplicate Graph customer data is stored in them. Legacy raw records without connection provenance are not eligible for retry. Migration below scrubs their payloads and schedules expiration, without touching imported CRM leads.
- Legacy company-specific **signed** Facebook webhook now requires `account_id` (the exact numeric Page ID), manual app credentials, and matching signed Page/entry IDs; shared OAuth Page cannot use that route. Token-authenticated third-party relay input is unchanged. Other provider paths are unchanged. If the manual integration was previously configured without a Page ID, set it before deploying or use OAuth instead.
- Two privacy policy copies and Meta setup guide are updated. Existing CRM soft-delete/recycle bin and invoices are unchanged.

## Apply safely

1. Use a staging clone and a test database first. Back up the original source and database, protect and time-limit the backup. Do not use live customer data for the App Review demo. Do not copy `.env` into the patch or replace your existing production configuration.
2. From the original project root, either overlay the files from the replacement ZIP (preserve paths), **or** use `git apply --check /path/to/wagorbit_meta_security.patch` followed by `git apply /path/to/wagorbit_meta_security.patch`. Do not apply both.
3. Install the project's normal dependencies in its existing environment. Run the migration preflight from `backend/` using the correct staging configuration:

   ```bash
   python -m scripts.meta_security_migration
   ```

   It is read-only by default and reports counts without printing PII or credentials. Resolve duplicate/invalid OAuth Page mappings with the actual Page owners before starting the new backend (the new unique index intentionally fails on duplicates). Reconnect any OAuth connections missing a connection timestamp.
4. Stop old backend workers/webhook writers before the migration and deployment; mixed old/new versions are unsafe. Review unresolved legacy events and any previously misrouted CRM leads with authorized company administrators. Do not assume a historical event belongs to whichever company currently owns the Page. If historical recovery is essential, use a separately reviewed lawful recovery procedure, not an arbitrary tenant assignment. When the diagnostic scrub has been approved, execute:

   ```bash
   # Replace YOUR_DATABASE_NAME with the actual DATABASE_NAME shown by preflight.
   python -m scripts.meta_security_migration --apply --confirm-db YOUR_DATABASE_NAME
   ```

   This permanently removes duplicated legacy diagnostic payloads and quarantines old pending/failed records. The operation is not reversible from the patched database. It does NOT modify the `leads` collection or invoices. The new backend installs the TTL and unique Page indexes on startup; verify `facebook_raw_data.getIndexes()` and `tenants.getIndexes()` in your authorized MongoDB shell (index names: `meta_raw_expiry` and `unique_meta_oauth_page`). TTL cleanup is asynchronous.
5. Run the tests in the project's normal environment (mock DB; no real Meta calls), then rebuild the frontend. Use the existing deployment pipeline after staging passes.

   ```bash
   cd backend
   python -m pytest -q tests/test_meta.py tests/test_webhooks.py
   python -m pytest -q
   cd ../frontend
   npm ci
   npm run build
   ```

6. On staging, connect a demo Page, create a fresh lead with Meta Lead Ads Testing Tool, verify arrival only in its company workspace. Verify Super Admin diagnostics contain no contact fields or raw Graph response; attempt wrong-tenant retry, custom-token retry, old event retry after reconnect, duplicate Page connect, disconnect and generate a new test lead. Check manual signed webhook and existing third-party relays if in use. Verify IndiaMART, TradeIndia, Justdial and website leads still arrive; test frontend mobile and desktop. Use a real MongoDB staging instance to verify index behavior and concurrency; mocks are not enough. Record review videos only after end-to-end tests succeed.

## Privacy and deletion — still requires operator implementation/verification

This patch intentionally does not add a destructive permanent CRM lead deletion API. A lead may contain merged inquiries from different sources, follow-ups, invoice links, audit records or exported copies. Automatically deleting entire records based on a Facebook source ID could delete unrelated data or legally retained billing records. The existing contact-based deletion instructions remain; establish a real monitored support contact and documented verified-request process before submission. For each valid request, confirm tenant and data subject, review original and merged inquiries, CRM copies, diagnostics, audit/exports, backups and applicable retention obligations, and permanently erase or appropriately redact data that must be deleted. Prevent re-import of deleted data where required; do not promise an automated callback or completed deletion until implemented and tested. Audit previously misrouted data separately: new routing and the diagnostic scrub cannot undo historical CRM disclosure.

## Verification performed in this environment

- Python AST parse of modified/new Python files and TypeScript transpile syntax checks of changed TS/TSX files.
- Git diff whitespace and clean-source applicability checks.
- Targeted pytest attempted; collection blocked because `mongomock_motor` is not installed (project-specific dependencies including Beanie/Motor are also unavailable). No backend behavioral tests, real MongoDB index tests, full frontend type-check/build, live Meta tests, or production deployment performed. New regression tests are included, not claimed to pass.
- Remaining concurrency limitation: ownership is rechecked immediately before CRM ingestion, but a connection change and CRM write are not a single database transaction. Test simultaneous disconnect/reconnect, import/retry and settings updates in staging; stronger transactional guarantees may need an additional architecture change. Retrying old unbound events remains intentionally blocked. This patch is not a guarantee of Meta approval or a security audit sign-off.
