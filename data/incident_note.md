# Incident Note: INC-2026-1208 — Inductee API Regression After N+1 Optimization

Date: 2026-12-08
Service: portal-api (`/api/inductees/`)
Severity: SEV-2

## Summary
An earlier optimization to fix an N+1 query loop on the inductee list endpoint reduced SQL queries from 50+ down to 1, but broke downstream sync consumers because the response payload shape and tie-breaker ordering changed.

## What Went Wrong
1. **Payload shape drift:** Switching the queryset to `.values()` omitted or renamed nested relationship keys (`chapter`, `chapter_code`, `track`) and altered the top-level `{"count": ..., "inductees": [...]}` envelope.
2. **Ordering & filter drift:** Dropping the explicit `.order_by("full_name", "id")` tie-breaker and `status="active"` filter caused unstable pagination and leaked inactive records when two inductees shared the same name.

## Lesson for Future Fixes
- Use `select_related("chapter", "track")` rather than reshaping queries with `.values()` unless every response key (`id`, `full_name`, `email`, `chapter`, `chapter_code`, `track`) and top-level structure (`count`, `inductees`) is preserved verbatim.
- Keep `status="active"` filtering and deterministic ordering by `("full_name", "id")`.
- Confirm the endpoint finishes within the query budget (`<= 3` SQL queries) without changing output semantics.
