# Agentic hackathon project (working title)

> Draft, 2026-12-15. Tracks haven't been announced. No app code exists yet.

An app that hands real maintenance work (slow routes, security holes) to
coding agents, then checks their fixes with a grader they can't see. A fix is
accepted only if it's **just as good** (behaviour tests pass on the old and new
code), **better** (the target test fails on the old code and passes on the
new) and **not less safe** (no new security findings).

The process comes from hand-run work on a Django member portal. There, one
page went from 5,207 queries and 4.4 s at p95 to about 75 ms, with its
behaviour checked against the original on hundreds of random datasets.

| File | What |
|---|---|
| `DESIGN.md` | The design: process, internals, UI, hackathon scope, open questions |
| `SPONSORS.md` | Sponsors (Entire, AIsa, Snyk, Ludyte) and possible fits; nothing integrated yet |
| `AGENTS.md`, `GEMINI.md` | Agent instructions (identical; GEMINI.md is read by Antigravity) |
| `HANDOFF.md` | Current state and next steps (not committed) |
