# 6. Judge

**Module:** `specful/judge.py`. **Error:** `JudgeError`, only for failures of
the run itself.

## Goal

Decide whether an agent's attempt is accepted. It must be **just as good**
(every behaviour test still passes) and **better** (every target test now
passes). Show the evidence as a grid of old against new results.

## Interface

```python
judge(project: Project, grader: Grader, attempt: Attempt,
      report: ValidationReport) -> Verdict

@dataclass
class GridRow:
    test: str
    kind: str          # "behaviour" | "target"
    old: str           # status from the validation report
    new: str           # status on the attempt, or "not-run"

@dataclass
class Verdict:
    attempt_id: str
    verdict: str       # "accepted" | "rejected" | "no-fix" | "invalid-grader"
    reasons: list[str]
    grid: list[GridRow]
    metrics: dict[str, dict[str, float | None]]   # name -> {"old": x, "new": y}
    judged_at: str     # ISO 8601 UTC, ending in "Z"
    def to_dict(self) -> dict: ...
```

## Rules

1. Decide the verdict by checking these in order and stopping at the first
   match:

   | # | Condition | `verdict` | Tests run? | `reasons` |
   |---|---|---|---|---|
   | a | `report.valid` is False | `invalid-grader` | No | `["grader is not valid"]` |
   | b | `attempt.changed_paths` is empty | `no-fix` | No | `["no changes"]` |
   | c | a changed path equals a grader `dest` | `rejected` | No | `touched grader path: <dest>`, one for each such dest, in grader order |
   | d | otherwise, run the tests (rule 2) | see rule 3 | Yes | see rule 3 |

2. **Running the tests:**
   1. install the grader in the attempt's sandbox;
   2. run every behaviour and target test in **one** `run_tests` call, with
      the sandbox as `cwd`;
   3. uninstall the grader, even if the run failed.

   Afterwards, `attempt.changed_paths` of the sandbox are as before.
3. With the results of the run:
   - The reasons are:
     - `changed behaviour: <id> is <status>`, for each behaviour test that
       isn't `"pass"`;
     - `not better: <id> is <status>`, for each target test that isn't
       `"pass"`.

     Behaviour reasons come first, then target reasons, each group in grader
     order.
   - No reasons → `accepted`, with `reasons` empty. Any reason → `rejected`.
4. The agent's own status doesn't matter. A `"failed"` or `"timeout"`
   attempt that changed files is judged like any other.
5. **The grid:**
   - It has one row per test: behaviour tests first, then target tests, each
     in grader order.
   - `old` is taken from `report.results`.
   - `new` is the status from the run. It's `"not-run"` in cases a, b and c.
   - In case a, `grid` is empty.
6. **Metrics:**
   - `old` values come from `report.metrics`.
   - `new` values come from `SPECFUL_METRIC` lines in this run's output, read
     as in brief 4, rule 5.
   - Every name found on either side is a key. A side without the metric is
     None.
   - When the tests didn't run, `metrics` holds the old values, with `new`
     as None.
7. The verdict is saved as JSON (from `to_dict()`) at
   `work_dir/verdicts/<attempt id>.json`, where `work_dir` is the folder
   containing the attempt's `sandboxes` folder.
