# Specful on a real production app

December 2026. Specful was run on a real Django 4.2 / Django REST Framework
web app in production use. The app's code, data and tests are private, so
this report gives only the method and the numbers. Problems are labelled
by letter instead of by endpoint.

## Questions

1. Can a coding agent redo performance fixes that a developer made by hand,
   without changing behaviour?
2. Does Specful's memory (Cognee) stop the agent repeating a mistake it was
   told about?
3. Is Cognee's recall better than pasting every past lesson into the prompt?

## Problems

Eleven endpoints (lists, leaderboards, histories) had an N+1 query pattern, and each had been fixed by
hand. For example, problem A ran **120 SQL queries per request** with 13
rows listed. Each fix came with its own tests, written from a spec before
or alongside the fix. Each hand-made fix became one Specful problem:

- **Old code:** the commit just before the fix. Agents start here.
- **Hidden checks:** the fix's own tests. One target test (the query count
  must not grow with the number of rows) and 9–22 behaviour tests (fields,
  values, types, order, permissions, status codes, headers, known errors
  kept as they were). Tests for behaviour that a fix changed *on purpose*
  are left out, since they are not part of the speed fix (2 problems, 5
  tests).
- **Prompt:** issue-style, from the spec: "this endpoint runs queries for
  every row; make the count constant; keep every response exactly as it
  is". The agent never sees the tests, their names or file paths, and
  Specful checks the prompt for leaks.
- **Validity:** `specful validate` confirmed, for all 11, that every
  behaviour test passes on the old code and the target test fails.
- **Hand-made fix:** replayed through Specful and judged like an agent.
  All 11 final hand-made fixes were accepted.

**Agent:** Specful's Novita agent (`deepseek/deepseek-v4.1-flash`), given
the backend folders as context (about 47k tokens in, about 50k out per run).
**Verdict:** accepted only if every behaviour test still passes and the
target test now passes.

## 1. The agent redoes most fixes

Three cold runs (no memory) per new problem:

| | Problems | Accepted runs |
|---|---|---|
| Solved every time | 8 of 10 | 24 / 24 |
| Solved sometimes | 1 of 10 | 1 / 3 |
| Never solved | 1 of 10 | 0 / 3 |

On problem A, the first hand-made version was **rejected** by Specful (120
→ 4 queries, but 2 of 15 behaviour tests failed). By hand, those two
changes had needed a 100-dataset comparison to find.

## 2. Memory: does a lesson stop a repeated mistake?

The three problems where the agent makes mistakes (A, B, C) were run about
30 times per arm, in three arms that took turns:

- **none:** no lessons.
- **Cognee:** Cognee memory holds every seed lesson for all three
  problems; the prompt gets what Cognee recalls for this problem.
- **paste:** the same lessons, all of them, pasted into the prompt.

Seed lessons came from earlier rejected attempts (the agent's own, and on
A the first hand-made version). Each run started from the same memory;
nothing carried over between runs. A run "repeated a mistake" if it failed
a behaviour check that a seed lesson was about.

| Problem | Arm | Accepted | Repeated a seeded mistake |
|---|---|---|---|
| A | none | 16 / 30 | **11 / 30** |
| A | Cognee | 21 / 30 | **0 / 30** |
| A | paste | 24 / 30 | **0 / 30** |
| B | none | 12 / 29 | 14 / 29 |
| B | Cognee | 16 / 29 | 11 / 29 |
| B | paste | 17 / 29 | 9 / 29 |
| C | none | 6 / 30 | 24 / 30 |
| C | Cognee | 1 / 30 | 29 / 30 |
| C | paste | 3 / 30 | 27 / 30 |

- **When the lesson was specific, memory removed the repeated mistake.**
  On A, repeated mistakes fell from 11 of 30 to 0 of 30, with Cognee and
  with pasting (Fisher exact, p = 0.0003 each). A's lessons were written
  as instructions, such as "the total must round exactly like the model's
  own total".
- **A vague lesson did not help.** C's lesson only named the check
  ("keep this behaviour as before: <the test's name, in words>"), and runs
  with it did no better. B's lessons were of the same kind: fewer
  repeats with memory, but not significant (p ≈ 0.3).
- **Pooled over A–C:** repeated mistakes 55% (none), 45% (Cognee), 40%
  (paste), not significant (p = 0.23 and 0.07).
- **Cognee vs paste:** no measurable difference here. With 9 lessons in
  all, pasting them is cheap; Cognee's selective recall should matter with
  a long history, which this run did not test.
- **Speed held:** every accepted run made the endpoint constant (problem A:
  120 → 4–11 queries).

**Takeaway:** memory works as well as its lessons. Specful's lessons come
from each check's public hint, so a problem's hints should say what to do,
not only what was checked.

## Cost

267 benchmark runs plus 30 warm-up runs, about $22 of Novita credit in all
(about $0.07 per run; Cognee recall about $0.001 per run). Runs were capped
by counting each answer's tokens, because the provider's balance updates
late.

## Changes to Specful from this work

A real repository broke assumptions the small demo app hadn't tested. The
fixes are generic:

1. **Streamed answers and retries.** Slow answers were cut off at about
   three minutes: 7 of the first 9 runs returned nothing. The agent now
   streams, and retries dropped connections, 429s and 5xx errors.
   Afterwards, 0 of 297 runs were lost.
2. **Chosen context.** By default, the agent sent the first 64 KiB of
   tracked files and skipped any file over 24 KiB. On this app, that dropped
   the very file to fix. `--include`, `--max-context-kb` and `--max-file-kb`
   now choose what the model sees.
3. **Search/replace edits.** The model can change a large file without
   echoing all of it back. All edits are checked before anything is written,
   so a bad replacement leaves every file as it was.
4. **A project's own memory.** A `[memory] root` setting in `specful.toml`
   gives each project its own Cognee store, so one project's lessons never
   reach another's prompts.
5. **Token usage.** The agent logs each answer's token counts
   (`novita-usage`), so a benchmark can keep to a budget.
