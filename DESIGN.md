# Design (draft, 2026-12-15)

Status: a draft. No app code exists yet. **Track: 4, AI Code Review and
Governance** (chosen 2026-12-15). Required stack: Cognee as the memory
(section 7c) and Entire for the build history (section 7d). Submissions close
2026-12-15 at 4:30 PM PST.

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

**The tool automates that process:** finding the problems, writing specs, checking
the graders, handing the work to agents, and judging their fixes.

**And it remembers.** Without memory, every agent repeats the last agent's
mistake, and nobody can say later why a fix was rejected. Specful keeps each
review's lesson in a Cognee knowledge graph, recalls it before the next agent
starts, and answers questions about past reviews (section 7c).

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
| 1. Find | Run load tests, query counts and security scans; list problems ranked by cost | Pick the problems to work on | Snyk (findings list, brief 8) |
| 2. Spec | A strong model drafts the spec, decision tables and test list | Approve or reject each decision | |
| 3. Grader | Write the grader tests and validate them (section 3) | Look over any failures | |
| 4. Hand off | Recall lessons from memory, add them to the short prompt, and give it to each agent in its own isolated copy of the project | None | **Cognee** (recall) |
| 5. Judge | Run the grader, the old-vs-new comparison and the security scan | Read the verdict | Snyk (stretch, brief 8) |
| 6. Remember | Store the verdict's lesson; take the person's feedback | Correct a verdict if needed | **Cognee** (remember, improve) |
| 7. Report | Before/after numbers, an agent comparison, and answers about past reviews | Merge or reject | Cognee (`ask`) |

Specful itself is built in Entire-tracked sessions (section 7d).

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
| **Memory** | Lessons, notes and Entire checkpoint excerpts in Cognee; recalled into prompts and answers | Brief 9. A leak guard keeps hidden test names out of memory |
| **Job runner** | Queues and runs steps; attempts run in parallel | |

Rough data model:

- **Project** → many **Problems**.
- A **Problem** → one **Spec** (with **Decisions** and **GraderTests**) → many
  **Attempts**.
- An **Attempt** → agent, sandbox, diff, session link, **Verdict**
  (test × old/new grid, metrics, scan findings).

## 6. Interface: a command-line tool

Decided 2026-12-15: there's no web UI. Everything runs from the terminal
(`tasks/07-results.md`). Every reading command takes `--json`, so a UI, CI
check or bot can be built on top later.

| Command | Does |
|---|---|
| `specful problems` | List the problems and whether each grader is valid |
| `specful findings` | List security findings at a commit (brief 8) |
| `specful validate <problem>` | Prove the grader separates old code from fixed code |
| `specful run <problem> --agents a,b` | Agents attempt the fix in parallel, then get judged |
| `specful report <problem>` | **The demo:** one row per agent, with verdict, behaviour x/y, target x/y and security old→new |
| `specful show <attempt>` | One attempt: reasons, the old/new test grid, metrics, findings, and its diff, transcript or prompt (`--prompt` shows the memories it got) |
| `specful remember notes\|checkpoint <file>` | Load an incident note or an Entire checkpoint excerpt into memory |
| `specful ask "<question>"` | Ask the memory, for example "why was the opencode fix rejected?" |
| `specful feedback <attempt> "<note>"` | Correct or add to a verdict's lesson (Cognee `improve`) |
| `specful forget <kind> --yes` | Clear one memory dataset |

Spec review (approving decisions) happens in the spec files themselves, not
in a screen.

## 7. Hackathon scope (MVP)

**Goal:** show that memory changes the outcome, across a restart.

1. Before the demo: load an incident note (`remember notes`) and one Entire
   checkpoint excerpt (`remember checkpoint`). These are the two sources.
2. `specful run`: an agent's fix is fast but changes the response, so it is
   **rejected**. Its lesson goes into Cognee.
3. Quit. In a fresh terminal, `specful run` again: `lessons recalled: 1`,
   `show --prompt` shows the lesson in the prompt, and the fix is
   **accepted**.
4. `specful ask "why was the first fix rejected?"`, and a question only the
   checkpoint can answer (the stretch goal: the app explains its own
   development).
5. `specful feedback` on a verdict, then ask again (memory that learns).

**Must ship:** briefs 1–7 and 9, on the small demo project (section 8).
In brief 7, `--json`, colour and `show --diff/--transcript` can wait.

**Stretch goals, in order:**
- brief 8 (Snyk finding → verified fix);
- the Cognee MCP server instead of the Python package;
- an ontology for reviews (problem, attempt, agent, verdict, lesson);
- an Entire Trail with review agents, acting on one finding.

**Also do:** scan this repo with Snyk and fix what it finds (5% of the
score).

## 7b. Stretch: Snyk finding → verified agent fix

Decided 2026-12-15; a stretch goal since the problem statement came out
(Snyk is 5% of the score, and scanning our own repo covers most of it). The
specification is `tasks/08-security.md`.

1. Snyk lists findings in the target, scanning in a sandbox.
2. A person picks one and writes a problem: the usual grader, plus
   `must_fix = ["<rule>:<path>"]`.
3. Validation also checks that the finding is present on the old code.
4. Agents attempt the fix.
5. The judge accepts only when:
   - the behaviour tests pass;
   - the target tests pass;
   - the finding is gone;
   - **no new finding** appeared.
6. `report` and `show` show findings `old → new`.

The scanner is any command that prints SARIF, so the hidden tests use a fake
scanner and Snyk plugs in through configuration.

## 7c. Cognee: the memory (required)

The specification is `tasks/09-memory.md`. Judges disqualify an app that
works the same without Cognee, and in Specful it doesn't: without memory
there are no lessons, no `ask` and no learning from feedback.

| Requirement | How Specful meets it |
|---|---|
| Two small sources | `notes` (a sample incident note) and `checkpoints` (an Entire excerpt); `verdicts` grows during the demo |
| Recall at runtime | `run` recalls lessons before agents start; `ask` recalls on demand |
| Memory across a restart | Run 2 starts in a fresh process and still gets run 1's lesson |
| Load-bearing | The lesson is what turns a rejection into an acceptance |
| Bonus: learns | `feedback` calls Cognee `improve` |
| Bonus: visible memory | `show --prompt` shows exactly which memories reached the agent |
| Bonus: explains its own development | A checkpoint excerpt in memory answers "why was it built this way?" |

**Memory must never leak the graders.** Lessons are written from public
hints, never from test ids, and every text is leak-checked before it enters
memory or a prompt (brief 9, rule 4).

## 7d. Entire: how Specful was built (required)

- The user mirrors the repo on Entire and runs `entire enable` **before
  agy's first code change**.
- Commit small and often; each commit of agent work gets a checkpoint.
- **The decision to demo:** a candidate is "hidden graders: the agent never
  sees the tests" or "lessons come from hints, not test ids". Note the
  checkpoint id when the decision is made.
- **Checkpoints are public** (they hold full transcripts and are pushed with
  the code). Keep hidden grader content and anything about the HKN portal out
  of tracked sessions, and check `entire checkpoint explain <id> --full`
  before every push.

## 8. The demo project

**Changed 2026-12-15:** the rules ask for sample data only, and there's no
time to scrub and clear the HKN portal. The demo target is a **small sample
project** written today: one slow endpoint with a known fix, one behaviour a
careless fix breaks, and a grader with hints. It lives outside this repo, like
the graders, so agents can't read the answers. The HKN numbers stay in the
pitch as the story of where the process came from.

## 9. Stack (proposal)

- **Backend:** Python. The graders are Django tests, so Python keeps the
  judge simple.
- **Interface:** a command-line tool only (`argparse`), with `--json` output.
- **Storage:** SQLite.
- **Agents:** run through their command-line tools.
- **Memory:** Cognee (the `cognee` package, with an LLM key in `.env`, never
  committed). It's the only dependency, imported only in `specful/memory.py`.

## 10. Open questions

1. ~~Hackathon rules on pre-event code~~: answered 2026-12-15. Hacking starts
   at 10:30 AM; all app code is written today, in Entire-tracked sessions.
2. **Main user:** a team lead or someone comparing agents? Track 4 suggests
   the team lead (reviewer).
3. ~~Sponsors~~: answered. Cognee and Entire are required; Snyk is a 5%
   bonus. AIsa and Ludyte aren't in the problem statement.
4. **Team size** and time available.
5. ~~HKN permission~~: no longer needed; the demo uses a sample project.
6. **Which LLM provider** Cognee uses, and whose key.
7. **Which decision checkpoint** to demo (section 7d).
