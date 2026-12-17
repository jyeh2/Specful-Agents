# Specful

**Code review for AI agents: a hidden exam they can't game, and a reviewer
that remembers.**

Agentic AI Hackathon 2.0, **Track 4: AI Code Review and Governance**
(2026-12-15). Built with **Cognee** (memory) and **Entire** (session
checkpoints).

## Why

Coding agents can now fix a slow page in minutes, and cheap agents can too.
The hard part is trusting the fix. An agent that can see the tests can bend
the tests, and a fix can make a page fast while quietly changing what it
returns.

We first ran this process by hand on a real Django member portal. One page
went from 5,207 queries and 4.4 s at p95 to about 75 ms, and its behaviour
was checked against the original on hundreds of random datasets. One grader
caught all 22 deliberately wrong fixes written to test it. It worked, but it
took a person, a strong model and many hours per fix. Specful automates it.

## How it works

Every problem gets a **hidden grader**: test files the agent never sees.
The agent gets only a short, issue-style prompt and its own sandbox (a git
worktree of the project). A fix is **accepted** only when it is:

- **just as good:** every behaviour test passes on the old and the new code;
- **better:** every target test fails on the old code and passes on the new.

Before any agent runs, `validate` proves the grader can tell old code from
fixed code. Every verdict comes with evidence: an old-vs-new test grid,
metrics before and after (such as query counts), the diff, the transcript,
and the exact prompt the agent saw.

**It remembers.** After each verdict, Specful stores a short lesson in a
Cognee knowledge graph. Before the next agent starts, it recalls the lessons
for that problem and adds them to the prompt, so agents stop repeating the
last agent's mistake. Lessons are written from public hints, never from
test names, and every text is leak-checked before it reaches memory or a
prompt. Anyone can ask the memory why a fix was rejected, or, from loaded
Entire checkpoint excerpts, why Specful itself was built the way it was.

## The demo

1. An agent makes a slow list endpoint fast, but changes the order of tied
   rows. The judge **rejects** it, and the lesson goes into Cognee.
2. Quit. In a fresh terminal, run again: `lessons recalled: 1`,
   `show --prompt` shows the warning that reached the agent, and the fix is
   **accepted**.
3. `ask "why was the first fix rejected?"`; then a question only an Entire
   checkpoint can answer.
4. `feedback` on a verdict, then ask again: memory that learns.

The demo project and its graders live outside this repo, so agents (and
readers) can't see the answers.

## Use it

Python 3.11+. The only dependency is `cognee` (with an LLM key in `.env`,
never committed).

```sh
python -m specful --config specful.toml problems
python -m specful --config specful.toml validate <problem>
python -m specful --config specful.toml run <problem> --agents a,b
python -m specful --config specful.toml report <problem>
python -m specful --config specful.toml show <attempt> [--diff | --transcript | --prompt | --json]
python -m specful --config specful.toml remember notes|checkpoint <file>
python -m specful --config specful.toml ask "<question>" [--json]
python -m specful --config specful.toml feedback <attempt> "<note>"
python -m specful --config specful.toml forget verdicts|notes|checkpoints --yes
```

A config file (paths are relative to it):

```toml
[project]
name = "demo-portal"
path = "./demo-portal"
framework = "django"
test_command = ["/abs/path/to/venv/bin/python", "manage.py", "test", "-v", "2"]

[store]
graders = "./demo-graders"   # hidden graders, outside the project
work = "./specful-work"      # sandboxes, transcripts, results database

[agents.opencode]
command = ["opencode", "run", "{prompt}"]
```

Optional settings for a real-size project:

```toml
[project]
copy_untracked = ["app/migrations"]   # untracked files the tests need

[memory]
root = "./.specful-memory"   # this project's own Cognee store (default: shared)

[agents.novita]   # built-in agent; reads NOVITA_API_KEY from env or .env
command = ["/abs/path/to/python", "/abs/path/to/specful/novita_agent.py",
           "--prompt-file", "{prompt_file}",
           "--include", "app/", "--include", "AGENTS.md",   # what the model sees
           "--max-context-kb", "200", "--max-file-kb", "64"]
timeout = 600
```

The Novita agent streams its answer and retries dropped connections, so a
slow model isn't cut off, and it can edit large files by search/replace. See
`docs/real-app-benchmark.md` for a run on a production app.

Use an absolute path for the test command's Python: tests run in a fresh
sandbox copy, which has only the files git tracks. A grader is a folder with
`grader.toml`, `prompt.md` and its test files; see `tasks/02-grader-store.md`.

Tests: `python -m unittest discover -s tests -t .`

## Repo map

| Path | What |
|---|---|
| `specful/` | The tool: project, graders, sandbox, validate, agents, judge, store, cli, memory |
| `tests/` | Its tests (offline; a fake stands in for Cognee) |
| `tasks/` | Feature briefs: the contract each module is built to |
| `DESIGN.md` | The design: process, internals, commands, scope |
| `SPONSORS.md` | How Specful uses Cognee and Entire (required) and Snyk (bonus) |
| `data/` | Sample notes for memory |
| `docs/` | Write-ups, e.g. `real-app-benchmark.md` |
| `AGENTS.md`, `GEMINI.md` | Agent instructions (identical) |

Status (2026-12-15): briefs 1–7 and 9 are built. Brief 8 (a Snyk finding to
a verified fix) is a stretch goal.
