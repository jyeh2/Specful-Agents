# 1. Project connector

**Module:** `specful/project.py`. **Error:** `ProjectError`.

## Goal

Load a target project from the config file and run chosen tests in it,
getting back one status per test. Only Django is supported for now, but keep
the Django-specific parts small.

## Interface

```python
load_project(config_path: str | Path) -> Project

@dataclass
class Project:
    name: str
    path: Path                 # absolute, resolved
    framework: str             # "django"
    test_command: list[str]
    copy_untracked: list[str]  # default []
    env: dict[str, str]        # default {}

    def run_tests(self, test_ids: list[str], cwd: Path | None = None,
                  timeout: float = 600) -> TestRun: ...

@dataclass
class TestRun:
    results: dict[str, str]    # test id -> status
    exit_code: int | None      # None when the run timed out
    output: str                # stdout and stderr together, in order
    duration_seconds: float
    timed_out: bool
```

## Rules

### Loading

1. `path` in `[project]` is relative to the config file's folder, unless it
   is absolute.
2. Raise `ProjectError` when any of these is true:
   - the config file doesn't exist, or isn't valid TOML;
   - `[project]` is missing, or `name`, `path`, `framework` or
     `test_command` is missing;
   - `path` doesn't exist, or isn't the top folder of a git repository;
   - `framework` isn't `"django"`;
   - `test_command` isn't a non-empty list of strings;
   - an entry in `copy_untracked` is absolute or contains a `..` part.
3. `copy_untracked` and `env` are optional, defaulting to `[]` and `{}`.

### Running tests

4. `run_tests` runs `test_command + test_ids` as an argument list, never
   through a shell.
   - It runs in `cwd`, or in `project.path` when `cwd` is None.
   - The environment is the current one, with `project.env` added on top.
     `PYTHONUNBUFFERED=1` is set unless the current environment or
     `project.env` sets it (amended 2026-12-15).
5. Each test id must be a full method id with at least three dotted parts,
   such as `myapp.api.tests.LeaderboardTests.test_01_order`. If any id is
   shorter, or the list is empty, raise `ProjectError` before running
   anything.
6. `results` has **exactly** the requested ids as keys, and nothing else.
   Each status is one of `"pass"`, `"fail"`, `"error"`, `"skip"` or
   `"missing"`.
7. Statuses come from Django's verbose test output (`-v 2`). Each test
   reports one line, ending in ` ... <outcome>`:
   ```
   test_01_order (myapp.api.tests.LeaderboardTests.test_01_order) ... ok
   ```
   A test with a docstring puts the docstring's first line on the next line,
   and the outcome goes at the end of that line instead:
   ```
   test_02_ties (myapp.api.tests.LeaderboardTests.test_02_ties)
   Members with equal points keep their order. ... FAIL
   ```
   Outcomes map as follows:

   | Outcome | Status |
   |---|---|
   | `ok` | `"pass"` |
   | `FAIL` | `"fail"` |
   | `ERROR` | `"error"` |
   | `skipped` followed by anything | `"skip"` |
   | anything else | `"error"` |

   Output a test prints can land inside its result line, after ` ... `
   (stdout and stderr interleave). When the text after ` ... ` isn't one of
   `ok`, `FAIL`, `ERROR`, `skipped…`, `expected failure` or `unexpected
   success`, the outcome is the first such word on a later line before the
   next test line; if there's none, the status is `"error"` as above
   (amended 2026-12-15).
8. When a class's `setUpClass` fails, Django prints a line such as
   `setUpClass (myapp.api.tests.LeaderboardTests) ... ERROR`. Every
   requested test in that class that has no line of its own is then
   `"error"`.
9. A requested test that appears nowhere in the output is `"missing"`. This
   covers import errors and misspelt ids.
10. When the run takes longer than `timeout` seconds:
    - stop the process and every process it started;
    - set `timed_out` to True and `exit_code` to None;
    - give every requested test without a result the status `"error"`.
11. `output` holds everything the command printed, both streams merged in the
    order they were printed.
