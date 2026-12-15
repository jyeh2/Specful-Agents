# Design (draft, 2026-12-15)

Status: a draft for discussion. No app code exists yet. The tracks haven't
been announced, and the sponsor sections are placeholders.

## 1. The problem

Coding agents can now fix real problems in real codebases. Cheap ones can
too. The hard part is trusting the fix. Tests the agent writes itself, or can
see, prove little: an agent can change the test or the app until everything
passes. A fix can make the slow page fast and quietly change what the page
returns.

On the HKN portal, a Django + Svelte member portal, we ran a process by hand
that made agent fixes trustworthy:

- **Before:** the inductee list made 5,207 queries per request and took 4.4 s
  at p95.
- **After:** it took about 75 ms on the test server.
- **Proof the behaviour didn't change:** we compared the old and new code on
  hundreds of random datasets.
- **What it cost:** a person, a strong model and many hours per fix.

**The app automates that process:** finding the problems, writing specs, checking
the graders, handing the work to agents, and judging their fixes.

## 2. Who uses it

To decide (see section 10). The working assumption:

- **A team lead or maintainer.** They have a backlog of slow or insecure
  routes and want cheap agents to fix them safely. They approve specs and
  decide whether to merge.
- **A second audience:** people comparing agents, who want to know which
  agent fixed what, and at what cost.

## 3. Core idea: the hidden grader

Each task has a **spec**: the problem, the scope, decision tables and a
numbered list of tests. A strong model drafts it and a person approves it.
From the spec come **grader tests**, which the agent never sees. The agent
gets only a short issue-style prompt.

A fix is **accepted** when all three hold:

1. **Just as good:** every behaviour test passes on both the old and the new
   code.
2. **Better:** the target test (query count, latency or a security rule)
   fails on the old code and passes on the new code.
3. **Not less safe:** the security scan shows no new findings.

A grader is only trusted once it's been **validated**:

- the behaviour tests pass on the old code;
- the target test fails on the old code;
- a set of deliberately wrong fixes is caught. On HKN, one grader caught all
  22 wrong fixes written to test it.

## 4. The process

| Step | What happens | Person's role | Sponsor (idea) |
|---|---|---|---|
| 1. Find | Run load tests, query counts and security scans; list problems ranked by cost | Pick the problems to work on | Snyk |
| 2. Spec | A strong model drafts the spec, decision tables and test list | Approve or reject each decision | |
| 3. Grader | Write the grader tests and validate them (section 3) | Look over any failures | |
| 4. Hand off | Give each chosen agent the short prompt in its own isolated copy of the project | None | |
| 5. Judge | Run the grader, the old-vs-new comparison and the security scan | Read the verdict | Snyk |
| 6. Record | Store each agent session (prompt, transcript, commits) next to its result | None | Entire |
| 7. Report | Before/after numbers and an agent comparison | Merge or reject | |

AIsa and Ludyte aren't placed yet. Place them once their products are
filled in `SPONSORS.md`.

## 5. Internals

| Component | Job | Notes |
|---|---|---|
| **Project connector** | Points at a target codebase (a path or git URL) and knows how to run its tests | Start with Django; keep the interface generic |
| **Finder** | Runs load tests, counts queries per route, runs scans | HKN used k6 and Django query capture |
| **Spec store** | Specs, decisions and grader tests, outside every agent's sandbox | Agents must never be able to read it |
| **Sandbox manager** | One isolated copy of the target for each attempt (git worktree or container); stops on the first failure | On HKN, a worktree command that failed partway once ran its later steps in the real repo |
| **Agent adapters** | Run opencode, Antigravity, Claude Code and others through one interface: prompt in, diff and transcript out | Record model, time taken and cost |
| **Judge** | Runs the grader on the old and new code, the old-vs-new comparison and the scan; produces a verdict | Verdict = pass/fail for each test × old/new |
| **Results database** | Tasks, attempts, verdicts, metrics, session links | SQLite is enough |
| **Job runner** | Queues and runs steps; attempts run in parallel | |

Rough data model:

- **Project** → many **Problems**.
- A **Problem** → one **Spec** (with **Decisions** and **GraderTests**) → many
  **Attempts**.
- An **Attempt** → agent, sandbox, diff, session link, **Verdict**
  (test × old/new grid, metrics, scan findings).

## 6. UI

Three screens are enough for a hackathon:

1. **Problems:** one row per slow or insecure route, showing its queries,
   p95, scan findings and status (found, specced, graded, attempted, fixed).
2. **Spec review:**
   - the spec, with each decision shown as a card to approve or reject;
   - the grader validation: passes on old code, target fails on old code,
     wrong fixes caught.
3. **Attempts board:** for each problem, one column per agent, showing:
   - the test grid, with pass/fail on the old and new code;
   - before and after numbers;
   - security findings;
   - cost and time;
   - a link to the recorded session.
   This is the demo screen.

## 7. Hackathon scope (MVP)

**Goal:** one full run, done live, on one problem.

- Start from a spec and grader that already exist, for a problem in a scrubbed
  copy of the HKN portal.
- Show the spec review screen, with approval done live.
- Two or three agents attempt the fix in parallel, then the judge runs.
- The attempts board shows at least one agent passing and one failing (for
  example, fast but different JSON).

**Stretch goals:**
- the Finder running live;
- a spec drafted live by a strong model;
- the wrong-fix validation running live.

## 8. The demo project

The HKN portal stays out of this repo; it lives in `../hkn-portal-load-testing`.
For the demo we need a **scrubbed copy**: no production IP, no key file names,
no security findings for the live site, and fresh git history. That copy should
hold only the problems and specs we choose to show. Get the portal's owners to
OK this before showing their code publicly.

## 9. Stack (proposal)

- **Backend:** Python. The graders are Django tests, so Python keeps the
  judge simple.
- **UI:** a small web app. The framework is still to choose.
- **Storage:** SQLite.
- **Agents:** run through their command-line tools.

## 10. Open questions

1. **Hackathon rules:** is code written before the event allowed? If not,
   prepare only this doc, the demo project and the specs until it starts.
2. **Main user:** a team lead (start the UI from the Problems screen) or
   someone comparing agents (start from the Attempts board)?
3. **Sponsors:** what AIsa and Ludyte offer, and which tracks get announced.
4. **Team size** and time available.
5. **The HKN owners'** permission to use the portal in a public demo.
