# 8. Security: Snyk finding to a verified fix

**Module:** `specful/security.py`. **Error:** `SecurityError`.
**Builds on:** briefs 1–7. It doesn't change their rules; it adds to the
validation report, the judge and the command line.

## Goal

Make a security finding something an agent can fix, and prove the fix:

1. **Find:** a scanner (Snyk) lists the findings in the target.
2. **Spec:** a person picks a finding and writes its problem. This uses the
   usual grader, plus the finding it must remove.
3. **Fix:** agents attempt it as usual.
4. **Prove:** the judge accepts only when all three hold:
   - the behaviour tests still pass;
   - the chosen finding is gone;
   - **no new finding** appeared.

The scanner sits behind a command that prints SARIF, the standard JSON format
for scan results. Snyk's command-line tool can print SARIF, and any other
scanner that prints SARIF works too.

## Configuration

```toml
[security]
command = ["snyk", "code", "test", "--sarif"]   # check the flags against Snyk's docs
ok_exit_codes = [0, 1]    # optional; 0 = clean, 1 = findings (Snyk's convention)
timeout = 600             # optional, seconds
```

No `[security]` table means security is off: briefs 4, 6 and 7 behave exactly
as written, with no security fields or output.

A problem can name the finding it must remove, in its `grader.toml`:

```toml
[security]
must_fix = ["python/InsecureCookie:myapp/settings.py"]   # "<rule id>:<path>"
```

## Interface

```python
load_scanner(config_path: str | Path) -> Scanner | None   # None when off

@dataclass
class Scanner:
    command: list[str]
    ok_exit_codes: list[int]   # default [0, 1]
    timeout: float             # default 600
    def scan(self, checkout: Path) -> list[Finding]: ...

@dataclass
class Finding:
    rule_id: str
    level: str                 # "error" | "warning" | "note"
    message: str
    path: str                  # relative POSIX path inside the checkout
    line: int | None
    def key(self) -> str: ...  # "<rule_id>:<path>"

compare(old: list[Finding], new: list[Finding]) -> FindingDiff

@dataclass
class FindingDiff:
    new: list[Finding]         # in `new` but not `old`
    fixed: list[Finding]       # in `old` but not `new`

list_findings(project: Project, commit: str, work_dir: str | Path) -> list[Finding]
```

## Rules

### Scanning

1. `load_scanner` raises `SecurityError` in each of these cases:
   - `command` is missing, or isn't a non-empty list of strings;
   - `ok_exit_codes` isn't a list of integers;
   - `timeout` isn't a positive number.
2. `scan(checkout)` runs `command` with `checkout` as its working folder, as
   an argument list, never through a shell. The environment is the current
   one, plus `project.env`.
   - The scanner may write files, as Snyk does when caching.
   - **The scanner only ever runs in a sandbox, never in the real checkout.**
3. `scan` raises `SecurityError` in each of these cases:
   - the exit code isn't in `ok_exit_codes`;
   - the scan runs past `timeout` (stop the scanner and its child processes);
   - stdout isn't valid SARIF JSON.
4. **Reading SARIF.** Each item in `runs[*].results[*]` is one finding:

   | Field | Comes from |
   |---|---|
   | `rule_id` | `ruleId` |
   | `level` | `level`; when missing, `"warning"` |
   | `message` | `message.text` |
   | `path` | the first location's `physicalLocation.artifactLocation.uri` |
   | `line` | `region.startLine` of that location, or None |

   For `path`:
   - drop a leading `file://` and the checkout's own absolute path;
   - turn `\` into `/`;
   - a result with no location is skipped.

   A `level` other than `error`, `warning` or `note` (such as `none`)
   becomes `"note"`.
5. `scan` returns findings sorted by `path`, then `line` (None first), then
   `rule_id`.

### Comparing

6. Findings are matched by `key()` alone, not by line, because line numbers
   move when code changes.
7. Matching counts duplicates. If old has a key twice and new has it three
   times, there's one new finding of that key (the last one in `new`, in
   sorted order). If old has it three times and new has it once, two are
   fixed (the last two in `old`, in sorted order).
8. `FindingDiff.new` and `.fixed` keep the sorted order from rule 5.

### Listing findings (step 1: Find)

9. `list_findings` takes these steps:
   1. create a sandbox at `commit`, named `scan-<n>` (the smallest free n
      from 1 up);
   2. scan it;
   3. destroy the sandbox, even when the scan fails.

   With security off, it raises `SecurityError`.
10. `python -m specful findings --config <file> [--commit <id>]` prints one
    line per finding:
    - each line is `<level> <rule_id> <path>:<line>`, or `<path>` with no
      `:<line>` when there's no line;
    - `--commit` defaults to the project's HEAD;
    - it exits with 0, or with 2 on any error.

### Validation (adds to brief 4)

11. With security on, `validate` also scans the old code, in the same
    sandbox, **after** uninstalling the grader, so the grader's test files
    are never scanned. The report gains a field
    `findings: list[Finding] | None`, which is None when security is off.
12. Each `must_fix` key that isn't among the old findings makes the grader
    invalid, with the reason
    `security finding <key> not found on old code (must be present)`.
    These reasons come after all the test reasons.
13. A `must_fix` entry that isn't `<rule id>:<path>` (a non-empty rule id,
    a `:`, then a non-empty path) is a `GraderError` when the grader is
    loaded. `Grader` gains the field `must_fix: list[str]` (default `[]`).
    If `must_fix` is set while security is off, the grader is invalid, with
    the single reason `must_fix is set but security is off`.

### Judging (adds to brief 6)

14. With security on, when the judge runs the tests (case d), it also scans
    the attempt's sandbox **after** uninstalling the grader. It compares the
    old findings from the report with the new ones.
15. These reasons are added after the behaviour and target reasons:
    - `not fixed: <key>`, for each `must_fix` key still present, in
      `must_fix` order;
    - `new security finding: <key> (line <line>)`, for each new finding, in
      `FindingDiff.new` order. When the line is None, the text is just
      `new security finding: <key>`.

    Any reason means `rejected`.
16. If the scan fails (`SecurityError`), the attempt can't be proven safe.
    The verdict is `rejected`, with the reason
    `security scan failed: <error message>` added last.
17. The verdict gains a field
    `security: {"old": <count>, "new": <count>, "new_findings": [...], "fixed_findings": [...]}`.
    The findings are given as `{"rule_id", "level", "message", "path",
    "line"}` dicts. The field is None when security is off, or when the tests
    didn't run (cases a–c).

### Command line (adds to brief 7)

18. `show <attempt id>` gains a `security:` block after `metrics:`:
    - first `  findings: <old> -> <new>`;
    - then one line `  new: <key> (line <line>)` per new finding;
    - then one line `  fixed: <key> (line <line>)` per fixed finding.

    `(line <line>)` is left out when the line is None. Values follow brief 7,
    rule 16: scanner messages and paths are untrusted text.
19. `report` gains a `SECURITY` column after `TARGET`, showing
    `<old>-><new>`, such as `3->2`, or `-` when there's no security result.
20. With security off, there is no `security:` block and no `SECURITY`
    column.

### Keep in mind

- **Real findings about a live site must never go into this repo, the demo
  or the slides.** Use fixed findings, or a scrubbed demo copy.
- Get the target owner's permission before scanning their code with a cloud
  service.
