# 7. Results and the command line

**Modules:** `specful/config.py`, `specful/store.py`, `specful/cli.py` (with
`specful/__main__.py` calling it). **Error:** `StoreError`.

## Goal

Keep every validation, attempt and verdict in one SQLite database, and give
one command line to drive everything and read the results.

`report` prints the side-by-side comparison of agents: this is what the demo
shows. Every reading command also has `--json` for scripts.

## Interface

```python
# specful/config.py
load_paths(config_path: str | Path) -> tuple[Path, Path]   # (graders root, work dir)

# specful/store.py
class ResultsStore:
    def __init__(self, db_path: str | Path): ...     # creates tables if needed
    def save_report(self, report: ValidationReport) -> None: ...
    def save_attempt(self, attempt: Attempt) -> None: ...
    def save_verdict(self, verdict: Verdict) -> None: ...
    def get_report(self, problem_id: str) -> dict | None: ...
    def get_attempt(self, attempt_id: str) -> dict | None: ...
    def list_attempts(self, problem_id: str) -> list[dict]: ...

# specful/cli.py
main(argv: list[str] | None = None, memory: Memory | None = None) -> int
# returns the exit code; `memory` is for tests (brief 9)
```

## Rules

### Paths and storage

1. `load_paths` reads `[store] graders` and `[store] work`. Each is relative
   to the config file's folder unless absolute, and both are returned
   resolved.
   - Either key missing raises `StoreError`.
   - The work folder is created if it's missing.
2. The database is `work_dir/specful.db`.
3. Saving again with the same id replaces the old row:
   - attempts are keyed by attempt id;
   - verdicts by attempt id;
   - reports by problem id.
4. `get_report` returns the saved report's `to_dict()`, or None.
5. `get_attempt` returns `attempt.to_dict()` plus a `"verdict"` key: the
   verdict's `to_dict()`, or None. Unknown ids give None.
6. `list_attempts` returns, for one problem, the same dicts sorted by
   `started_at`, then by `id`.

### Commands

All commands take `--config <file>`. Commands that act on a problem or
attempt raise nothing to the user. On any error (invalid config, unknown
problem, attempt or agent, or a malformed id) they print one line,
`error: <message>`, to stderr and exit with 2.

7. `python -m specful problems`:
   - prints one line per problem in the grader store, sorted by id:
     `<id>  <status>  <title>`;
   - status is `valid`, `invalid` or `not-validated`, taken from the saved
     report in the database.
8. `python -m specful validate <problem id>`:
   - runs `validate`, then saves the report to the database (brief 4
     already saves `validation.json`);
   - prints `valid`, or `invalid` followed by one line `  - <reason>` per
     reason;
   - exits with 0 when valid and 1 when invalid.
9. `python -m specful run <problem id> --agents a,b` (brief 9, rule 13 adds
   memory: recalled lessons go into the prompt, verdicts are remembered):
   - needs a saved validation report; without one it prints
     `error: validate first` and exits with 2;
   - runs the agents with `run_attempts`, then judges each attempt;
   - saves every attempt and verdict to the database;
   - prints one line per attempt, `<attempt id> <status> <verdict>`, in the
     order given;
   - exits with 0.

### `report`: the comparison

10. `python -m specful report <problem id>` prints, in this order:
    1. `<problem id>: <title>`;
    2. `grader: valid`, or `grader: invalid` followed by `  - <reason>`
       lines, or `grader: not-validated`;
    3. an empty line;
    4. a table with one row per attempt, in `list_attempts` order.

    The table's header is `ATTEMPT  AGENT  STATUS  VERDICT  BEHAVIOUR  TARGET`.
    - Columns are separated by **at least two spaces**, padded so the columns
      line up.
    - `VERDICT` is the verdict word, or `-` when the attempt has no verdict.
    - `BEHAVIOUR` and `TARGET` are `<passed>/<total>`, counting `new` statuses
      of `"pass"` in the grid. When the tests didn't run, both are `-`.
    - With no attempts, the table is replaced by the line `no attempts`.
11. `report` exits with 0.

### `show`: one attempt

12. `python -m specful show <attempt id>` prints:
    1. `attempt: <id>`, `agent: <agent>`, `status: <status>`,
       `duration: <seconds, 1 decimal>s`, each on its own line;
    2. `verdict: <verdict or ->`;
    3. one line `  - <reason>` per reason;
    4. `tests:`, then one line per grid row:
       `  <old> -> <new>  <kind>  <test id>`;
    5. `metrics:`, then one line per metric, sorted by name:
       `  <name>: <old> -> <new>`.

       Whole numbers are written without a decimal point (`57.0` as `57`),
       and a missing value as `-`. The `tests:` and `metrics:` blocks are left
       out when they're empty.
13. `show <attempt id> --diff` prints the attempt's diff exactly, and
    `--transcript` prints its transcript file exactly. Nothing else is
    printed in either case.

### JSON and terminals

14. `problems`, `report` and `show` accept `--json`. They then print exactly
    one JSON document and nothing else:

    | Command | Document |
    |---|---|
    | `problems` | a list of `{"id", "title", "status"}` |
    | `report` | `{"problem": {"id", "title", "validation": <get_report or null>}, "attempts": <list_attempts>}` |
    | `show` | `get_attempt` |
15. **Colour only on a terminal.** Colour codes may be used only when stdout
    is a terminal and the `NO_COLOR` variable is unset. Otherwise output has
    no escape codes at all. The verdict is always written as a word.
16. **Agent text can't control the terminal.** Agent names, reasons, test
    ids and other values are printed by `problems`, `report` and `show`
    without `--diff`/`--transcript`. In those values, every control character
    (U+0000–U+001F, U+007F) other than the line breaks the format itself
    adds is printed as `?`. `--diff`, `--transcript` and `--json` are exempt.
    JSON escapes control characters anyway.
17. Commands that only read (`problems`, `report`, `show`) never change the
    database, the grader store or any sandbox.
