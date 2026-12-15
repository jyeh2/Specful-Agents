# 4. Grader validation

**Module:** `specful/validate.py`. **Error:** `ValidationError`, only for
failures of the run itself. An invalid grader is a normal result, not an
error.

## Goal

Before any agent runs, prove the grader can tell old code from fixed code:
on the old code, every behaviour test passes and every target test fails.

## Interface

```python
validate(project: Project, grader: Grader, work_dir: str | Path) -> ValidationReport

@dataclass
class ValidationReport:
    problem_id: str
    base_commit: str            # full commit id
    valid: bool
    results: dict[str, str]     # test id -> status on the old code
    reasons: list[str]
    metrics: dict[str, float]
    checked_at: str             # ISO 8601 UTC, ending in "Z"
    def to_dict(self) -> dict: ...

load_report(graders_root: Path, problem_id: str) -> ValidationReport | None
```

## Rules

1. `validate` takes these steps:
   1. create a sandbox at `grader.base_commit`, named
      `validate-<problem id>-<n>`, where n is the smallest number from 1 up
      that isn't in use;
   2. install the grader;
   3. run every behaviour test and every target test in **one**
      `run_tests` call;
   4. destroy the sandbox.

   The sandbox is destroyed even when a step fails.
2. `results` has exactly the behaviour and target test ids as keys.
3. `valid` is True only when both of these hold:
   - every behaviour test is `"pass"`;
   - every target test is `"fail"`.

   A target test that is `"error"`, `"skip"` or `"missing"` doesn't count as
   failing: a crashing test proves nothing.
4. `reasons` has one entry for each test that breaks rule 3. Behaviour tests
   come first, then target tests, each group in grader order. The text is
   exactly:
   - `behaviour test <id> is <status> on old code (must pass)`
   - `target test <id> is <status> on old code (must fail)`

   When the grader is valid, `reasons` is empty.
5. **Metrics.** An output line matching `^SPECFUL_METRIC (\S+) (-?\d+(\.\d+)?)$`
   records a metric, for example `SPECFUL_METRIC queries 57`. If the same
   name appears more than once, the last value wins. Values are floats.
   The text after the last ` ... ` of a line is also read this way, for a
   metric printed inside a test's result line (amended 2026-12-15).
6. The report is saved as JSON (from `to_dict()`) at
   `<graders root>/<problem id>/validation.json`, replacing any earlier one.
   - `load_report` reads it back as an equal `ValidationReport`.
   - It returns None when there's no saved report.
7. **The real checkout never changes** (see brief 3, rule 6).
