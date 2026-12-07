# Meta multi-Page and scale readiness — staging runbook

## Scope and boundaries
- One platform Meta app and existing callback/webhook URLs remain unchanged.
- Canonical shared-app Page ownership is keyed by Page ID in meta_page_connections. Multiple accounts and Pages can be connected to one tenant; another tenant cannot take an already claimed Page.
- The legacy primary Page fields remain a compatibility projection, not the shared-app routing source. Legacy manual integrations retain their separate signed-webhook path.
- OAuth pending sessions are scoped to the workspace and administrator and expire automatically. Account identity is optional if Meta does not return it.
- Signed shared-app events are persisted before acknowledgement. Workers use bounded batches, an exact-event claim, original connection generation checks and bounded transient retry.
- IndiaMART pull processing is bounded and scheduled/manual pulls share a cooldown claim. Other provider webhook formats are unchanged.
- Super Admin directory supports 25-row pages, server-side search and status filters. The old endpoint is retained for existing callers.

## Safe staging deployment
1. Keep this PR as draft until the latest commit's CI passes. Back up the MongoDB database, application configuration and encryption keys securely. Never put secrets in the repository.
2. Restore a sanitized representative database into staging and stop all old-version API/scheduler writers before starting this version. Do not mix old/new versions during the registry migration.
3. Start one API instance; initialization copies legacy OAuth Page records and preserves their connection generations. Verify migration completion and registry counts without printing tokens. Then start any additional API replicas.
4. Reconnect the test workspace with two authorized Facebook accounts, select multiple Pages, submit distinct test leads for each, verify isolated routing and disconnect one Page only. Confirm another company gets a conflict and cannot see the owner identity.
5. Exercise global pause/resume, workspace suspension/reactivation, expired permissions, partial batch failure, duplicate events, process restart during queued processing, and old-generation retry denial.
6. Verify existing manual Facebook, IndiaMART, TradeIndia, Justdial, website, leads, assignments, team access, billing, CSV export/import, notifications and audit flows. Re-record Meta App Review evidence if the UI/usage has materially changed.
7. For live release, use a monitored maintenance window, staged rollout and real Meta test leads. Do not merge or deploy solely because mocked CI succeeds.

## Recovery
- If a migration marker is incomplete after a crash, stop all writers and inspect ownership consistency before rerunning; never blindly delete a Page claim or expose token values.
- If a Page operation remains in connecting/disconnecting, keep ownership reserved. A platform operator must verify the external subscription state and the tenant's authorization before resolving it. Never move a pending operation to another tenant.
- Rollback is not a simple binary downgrade after multiple Pages have been connected: old code understands only one Page per workspace. Stop writers; preserve backups and all new leads; reconcile subscriptions and registry records before a coordinated rollback.

## Capacity validation
The mock-database 1,000-company directory test is a functional contract, not a throughput benchmark. Run actual load tests against staging MongoDB (replica set for cross-replica realtime updates) with synthetic data, multiple API replicas and a stub provider. Separately test real Meta OAuth and Graph limits.
- Test 1,000 tenants and an illustrative 5,000 Pages, mixed lead/invoice/dashboard/search traffic, duplicate bursts and provider failures. Set arrival rates and service-level targets using the expected production workload.
- Measure p95/p99 request and import latency, queue backlog age, retries, duplicate counts, MongoDB query plans and index use, CPU/memory, disk and connection pool pressure. Verify no cross-tenant imports or secret exposure.
- Exercise process crash/restart and concurrent ownership claims on real MongoDB; mocked tests do not prove distributed correctness.

## Remaining platform-wide work
- Full load/fault-injection test and real provider smoke tests are release gates.
- Evaluate atomic contact-level deduplication for non-Meta simultaneous provider deliveries, high-volume report exports, notification fan-out, global dashboard aggregate cost and server-side pagination of remaining platform-wide selectors.
- Token health monitoring and an operator reconciliation workflow need further verification; the current UI does not guarantee that a connected token is valid at all times.
- No blanket rewrite of unrelated business features is included; preserve their contracts and make further changes from measured bottlenecks.
