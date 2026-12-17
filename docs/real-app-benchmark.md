# Specful on a production app

I ran Specful on a Django 4.2 web app that is in production use. The app's
code, data and tests are private. This report gives my method and my
numbers, and it labels each problem with a letter.

## What I tested

I asked three questions. Can a coding agent redo speed fixes that I made by
hand? Does Specful's memory stop the agent from repeating a known mistake?
Does Cognee recall lessons better than a prompt that pastes in every lesson?

## How I built the problems

Eleven endpoints in the app ran one database query per row, and I had fixed
each one by hand. Endpoint A ran 120 SQL queries for a list of 13 rows. I
turned each of my fixes into a Specful problem.

The agent starts from the commit before my fix. Specful judges its change
with the tests I wrote for that fix. One target test checks that the query
count stays the same as the list grows. Between 9 and 22 behaviour tests
check fields, values, order, permissions and status codes. I left out 5
tests in 2 problems because those fixes changed behaviour on purpose.

The agent gets a short prompt written like an issue. The prompt says that
the endpoint is slow and that its responses must stay the same. The agent
never sees the tests or their names. `specful validate` confirmed that each
behaviour test passes on the old code and each target test fails. Specful
also accepted all 11 of my final fixes when it replayed them.

The agent is Specful's Novita agent with the model
`deepseek/deepseek-v4.1-flash`. It reads about 47k tokens of backend code
and writes about 50k tokens per run. Specful accepts a run only if the
target test and all behaviour tests pass.

## The agent redid most of my fixes

I ran the agent three times on each of the 10 newer problems, with no
memory. It solved 8 of those problems in all 3 runs. It solved one problem
in 1 of 3 runs and another in none.

Specful also rejected my own first fix for problem A. That fix cut the
queries from 120 to 4, but it failed 2 of 15 behaviour tests. I had needed
a comparison over 100 datasets to find those 2 changes by hand.

## Memory and repeated mistakes

I ran problems A, B and C about 30 times in each of three arms. The "none"
arm had no lessons. The "Cognee" arm recalled lessons from a Cognee store
that held all 9 seed lessons. The "paste" arm put all 9 lessons into the
prompt. The seed lessons came from earlier rejected attempts, and each run
started from the same memory. A run counts as a repeat if it failed a check
that a seed lesson covered.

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

On A, repeated mistakes fell from 11 of 30 to 0 of 30 in both memory arms
(Fisher exact test, p = 0.0003). The lessons for A told the agent what to
do, for example "the total must round like the model's own total". On B,
the memory arms repeated the mistake less often, but the gap was not
significant (p ≈ 0.3). On C, memory did not help. Its lesson only named the
failed check and gave no instruction.

Across the three problems, the agent repeated a seeded mistake in 55% of
runs with no memory, 45% with Cognee and 40% with paste. Neither gap is
significant (p = 0.23 and p = 0.07). Cognee and paste performed about the
same with only 9 lessons. Every accepted run on A kept the query count
constant, at 4 to 11 queries.

## Cost

I spent about $22 of Novita credit on 297 runs. A run cost about $0.07, and
a Cognee recall cost about $0.001. My runner counted each answer's tokens to
stay within budget. Novita updates its balance late, so the runner could not
rely on it.

## Changes to Specful

The larger codebase exposed five gaps in Specful. I fixed each one in a
general way.

1. The agent streams its answer and retries dropped connections and server
   errors. Before this change, 7 of the first 9 runs timed out after about
   three minutes. None of the 297 runs in this report was lost.
2. The flags `--include`, `--max-context-kb` and `--max-file-kb` choose the
   code that the model sees. The old defaults skipped the very file that
   needed the fix.
3. The model can edit a large file with search and replace. Specful checks
   every edit before it writes anything.
4. A `[memory] root` setting gives each project its own Cognee store.
5. The agent logs its token counts, so a benchmark can keep to a budget.
