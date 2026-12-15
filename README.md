# Agentic hackathon project (working title)

> Draft, 2026-12-15. Agentic AI Hackathon 2.0, **Track 4: AI Code Review and
> Governance**. No code exists yet.

A command-line tool that hands real maintenance work (slow routes, security holes) to
coding agents, then checks their fixes with a grader they can't see. A fix is
accepted only if it's **just as good** (behaviour tests pass on the old and new
code), **better** (the target test fails on the old code and passes on the
new) and **not less safe** (no new security findings).

**It remembers.** Each verdict's lesson goes into a Cognee knowledge graph.
Before the next agent starts, Specful recalls what earlier reviews learned
and adds it to the prompt, so agents stop repeating the same mistake. Anyone
can ask the memory why a fix was rejected, or how Specful itself was built
(from its Entire checkpoints).

The process comes from hand-run work on a Django member portal. There, one
page went from 5,207 queries and 4.4 s at p95 to about 75 ms, with its
behaviour checked against the original on hundreds of random datasets.

| File | What |
|---|---|
| `DESIGN.md` | The design: process, internals, commands, hackathon scope, open questions |
| `tasks/` | Feature briefs: the contract for building the tool |
| `SPONSORS.md` | How Specful uses Cognee and Entire (required) and Snyk (bonus) |
| `AGENTS.md`, `GEMINI.md` | Agent instructions (identical; GEMINI.md is read by Antigravity) |
| `HANDOFF.md` | Current state and next steps (not committed) |
