# Feature briefs

One brief for each feature in `DESIGN.md`. Build them in order, because each
one uses the ones before it. **Hackathon order (2026-12-15):** 1–7, then 9
(memory, required for judging), then 8 only if time is left. In brief 7,
`--json`, colour and `show --diff/--transcript` can wait.

| # | Brief | Module |
|---|---|---|
| 1 | [Project connector](01-project-connector.md) | `specful/project.py` |
| 2 | [Grader store](02-grader-store.md) | `specful/graders.py` |
| 3 | [Sandboxes](03-sandbox.md) | `specful/sandbox.py` |
| 4 | [Grader validation](04-validation.md) | `specful/validate.py` |
| 5 | [Agent runner](05-agent-runner.md) | `specful/agents.py` |
| 6 | [Judge](06-judge.md) | `specful/judge.py` |
| 7 | [Results and the command line](07-results.md) | `specful/config.py`, `specful/store.py`, `specful/cli.py` |
| 8 | [Security: Snyk finding to a verified fix](08-security.md) | `specful/security.py` (**stretch**: build after 9) |
| 9 | [Memory: Cognee remembers what reviews learned](09-memory.md) | `specful/memory.py` |

## How the briefs work

Each brief gives the goal, the interface (names, signatures, fields) and the
rules. The interface and the rules are the contract:

- Use exactly the names given.
- Return exactly the values described.
- Raise the errors listed.

Hidden grader tests check every brief against its contract. You won't see
them, and you must not look for them: they live outside this repo. Write
your own tests in `tests/`.

If a brief is unclear, or seems wrong, don't guess. Write the question in
your section of `HANDOFF.md` and carry on with something else.

## Conventions for all features

- **Python 3.11+ and the standard library only, except `cognee`.** The only
  dependency is `cognee`, imported only inside `CogneeMemory` (brief 9), so
  the rest of the package imports and tests without it. Add no others. Use `tomllib` for TOML, `sqlite3` for storage,
  `subprocess` for commands, `argparse` for the command line, and
  `unittest` for tests.
- **It's a command-line tool, with no web server or UI.** The package is
  `specful/` at the repo root. It must import with no side effects. The
  command line is `python -m specful <command>`.
- **Errors:** every error the package raises on purpose is a subclass of
  `specful.errors.SpecfulError`. Each brief names its own subclass, and all of
  them live in `specful/errors.py`.
- **Never use the shell.** Run commands as argument lists (`shell=False`).
- **Paths:** fields described as paths are absolute and resolved
  (`Path.resolve()`). Paths inside a project are relative POSIX strings, such
  as `myapp/api/tests.py`.
- **Status strings are lowercase,** exactly as each brief spells them.
- **Times:** durations are float seconds. Timestamps are ISO 8601 strings in
  UTC, ending in `Z`.
- **Never touch the target project's own checkout:** its branch, its HEAD and
  its working tree must be exactly the same after anything this app does.
- **Dataclasses:** where a brief lists fields, use a `@dataclass` with
  those field names. Each dataclass with a `to_dict()` returns plain JSON-safe
  values: paths become strings and nested dataclasses become dicts.

## The example configuration file

All features read one TOML file. A full example:

```toml
[project]
name = "demo-portal"
path = "../demo-portal"            # relative to this file
framework = "django"
test_command = ["./venv/bin/python", "manage.py", "test", "-v", "2"]
copy_untracked = ["myapp/api/migrations"]   # optional

[project.env]                      # optional, used when running tests
DJANGO_SECRET_KEY = "test-only"

[store]
graders = "../demo-graders"        # grader store root, relative to this file
work = "../specful-work"           # sandboxes, transcripts, results database

[agents.opencode]
command = ["opencode", "run", "{prompt}"]
timeout = 1800

[agents.other]                     # placeholder: any CLI agent
command = ["some-agent", "--prompt-file", "{prompt_file}"]
```
