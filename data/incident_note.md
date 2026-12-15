# Incident Note: INC-2026-1210

Date: 2026-12-10
Service: billing-webhook
Severity: SEV-2

## Summary
Between 14:12 UTC and 14:49 UTC, the `billing-webhook` service experienced 504 Gateway Timeout errors when processing invoice delivery callbacks.

## Root Cause
Release `v2.14.3` introduced a new lookup query on `invoice_events(external_delivery_id)` without a database index. Under normal webhook traffic, sequential table scans held PostgreSQL connections open past the 30s timeout and exhausted the `pgbouncer` connection pool (`POOL_EXHAUSTED_504`).

## Resolution
Rolled back `billing-webhook` to `v2.14.2` at 14:45 UTC and added the missing composite index in migration `20261210_add_invoice_events_idx` before re-deploying.
