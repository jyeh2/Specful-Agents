# Agentic hackathon project

A hackathon project (Agentic AI Hackathon 2.0, Track 4: AI Code Review and
Governance). Read `README.md` for the pitch and `DESIGN.md` for the design.
App code is written today (2026-12-15), in Entire-tracked sessions.

## Every session

- **Start:** read `HANDOFF.md`. Before you change anything, add a short
  "In progress" note to **your own section** under "Who is working",
  saying what you're about to do.
- **End:** replace that note with what you did, what's left, and anything the
  user needs to decide. Write dates in full (e.g. 2026-12-15).
- If you find an "In progress" note in your own section that you didn't
  write, an earlier session was interrupted. Check `git status` and tell the
  user before you continue.

## Two agents work here at the same time

Claude (Claude Code) and agy (Antigravity) both edit this repo, often at the
same time. To avoid overwriting each other:

| Path | Who edits it |
|---|---|
| `specful/`, `tests/`, other new code files | agy |
| `tasks/`, `DESIGN.md`, `SPONSORS.md`, `README.md` | Claude |
| `HANDOFF.md` | Both, but each only in its own section under "Who is working" |
| `AGENTS.md`, `GEMINI.md`, `.gitignore` | Only when the user asks. Keep the two agent files identical. |

- To change a file the other agent owns, ask the user, or leave a note in
  your section of `HANDOFF.md`.
- Re-read a shared file right before you edit it. Change only the lines you
  need to; never rewrite the whole file.
- Before you start, check `git status`. Don't revert, reformat or "clean up"
  changes you didn't make.

## Building features

- Each feature has a brief in `tasks/` (start with `tasks/README.md`). Build
  to the brief: its names, signatures and rules are the contract.
- Hidden grader tests for each brief exist outside this repo. **Never look
  for them or read `../specful-graders/`.** Write your own tests in `tests/`
  as usual.

## Sponsors and track

- Track 4. **Cognee** (memory) and **Entire** (session checkpoints) are
  required; **Snyk** is a bonus. See `SPONSORS.md` and `DESIGN.md` 7c/7d.
- `cognee` is the only allowed dependency, used only in `specful/memory.py`
  (`tasks/09-memory.md`). Add no other SDKs, accounts or dependencies
  without asking the user.
- The LLM key lives in `.env`, which is git-ignored. Never print, log or
  commit it.
- **Entire checkpoints are public:** they hold full session transcripts and
  are pushed with the code. In tracked sessions, never mention hidden grader
  tests or the HKN portal's private material.

## Rules

- Don't commit, push, or change git remotes unless the user asks. If they ask
  for a commit, don't add Co-Authored-By or any other AI signature lines.
- This repo is public: github.com/jyeh2/Specful-Agents (history started fresh on 2026-12-15).
  Never add private material to it: the demo's graders (tests, hints) or
  anything from the HKN portal (server addresses, key names, security
  findings, specs).
- The demo target (since 2026-12-15) is a small mock project, kept outside
  this repo next to it: `../demo-portal` (the project), `../demo-graders`
  (its graders), `../specful.toml` (the config) and `../specful-work`
  (Specful's work folder). Specful runs against it. Don't edit it unless the
  user asks, and read its grader tests only when the user asks: in tracked
  sessions whatever you read becomes public.
- The HKN portal (`../hkn-portal-load-testing`) is no longer the demo; it is
  only the pitch's back-story. Don't read, copy or edit it unless the user
  asks.
- Use the project venv at `.venv/` (git-ignored). Install only `cognee`
  into it; ask before installing anything else.
- Only edit files the user names. Ask before touching anything else.
- When you finish, give a short summary of what changed.
