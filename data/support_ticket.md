# Support Ticket: SUP-4821

Ticket ID: SUP-4821
Customer: Northstar Logistics
Opened: 2026-12-10 14:19 UTC
Status: Resolved

## Customer Report
Our automated invoice sync stopped receiving webhook confirmations at `/webhooks/invoice` right after 14:15 UTC. Retries are failing with HTTP 504 Gateway Timeout and error code `POOL_EXHAUSTED_504`.

## Engineering Notes
Linked to incident `INC-2026-1210` (`billing-webhook` release `v2.14.3` missing database index on `invoice_events`). Verified webhook delivery resumed for Northstar Logistics at 14:50 UTC after the rollback to `v2.14.2`.
