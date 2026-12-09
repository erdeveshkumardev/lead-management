# Meta Instant Forms and historical sync

## Company workflow
1. Open Company settings → Meta / Facebook Lead Ads. Connect the Page (existing Pages do not need to reconnect).
2. Click **Manage Forms & Sync** or **Select Forms** for a newly connected Page.
3. All Forms returned by the Page's authorized Graph edge are listed with search, pagination and optional provider counts. At least one Form must be selected. Deselecting a Form stops future imports for it, not previously imported CRM records.
4. Optionally map each selected Form's product, eligible sales assignee and available Meta question keys. Missing/inactive mappings fall back to the standard adapter/open pool. Repeat enquiries do not replace an existing owner.
5. Choose Only future leads, 7/30/60/90 days, or **All available historical leads**. The last option imposes no CRM age cutoff, but cannot recover Meta-expired/deleted/inaccessible records.
6. Save, then view recent job counts and progress. Page-level Sync Now and selected Form-level Sync Form use the chosen historical period. The job persists in MongoDB; the UI may be closed during import.
7. Automatic recovery is optional. It checks the most recent seven days every six hours and respects Page connection and per-Form enable times. Use explicit manual All available import for older gaps.

## Safety
- Existing connections with no Form selection continue their legacy all-Form webhook behavior. Newly connected shared-app Pages have pending selection and do not import until configured.
- Signed webhook admission and retry checks enforce current Page ownership, Form selection, event time and generation. Configuration revisions invalidate queued events from prior selection; reconciliation or manual sync can recover still-authorized selected Forms. Historical sync does not reactivate quarantined old webhook records.
- Historical jobs use the current authorized Page token and selected Graph Form edges. No token or customer answers are stored in job metadata. Only authorized company CRM leads store imported customer records.
- Form mapping references are tenant validated at configuration and import time. Product/staff option lists are bounded to 500 each. Form questions and lead counts are displayed only when Meta supplies them.
- Existing deduplication merges repeat contact enquiries into activity history; count of imported CRM records can be lower than Meta's submission count. Original submission timestamp is separate from CRM creation timestamp.
- Per-Page jobs are exclusive, use bounded cursor batches, retry transient failures, and are cancelled when ownership/configuration becomes invalid. After a crash/retry during a batch, already committed records may be counted as duplicates on replay; counts are not an exact accounting ledger.
- Job history retained for 30 days after termination. Failed imports appear in private Support Centre telemetry.
- No new paid service, dependency, or requested OAuth scope. Graph API permissions and rate limits still apply.

## Release validation
- Run latest CI (mock and real isolated MongoDB, frontend build, security checks).
- Test actual Page forms, archived forms if exposed, counts/questions, all-history import and repeat sync in staging. Confirm that unselected Form deliveries are rejected without Graph retrieval.
- Test ownership transfer, pause/reconnect, mid-import restart, invalid contacts, optional mappings, and live lead events. Confirm prior tenant data never appears.
- Measure queue backlog and Graph quota usage with production-representative 1,000-company traffic; automated test fixtures are not a production capacity benchmark.
- Meta may require existing app permissions/Advanced Access and business Leads Access grants; update App Review evidence to reflect the new feature.
