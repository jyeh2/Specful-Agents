# 2. Grader store

**Module:** `specful/graders.py`. **Error:** `GraderError`.

## Goal

Keep each problem's hidden grader (test files, which tests are which, and the
prompt agents get) in a folder that agents never see. Hand out only the
prompt. Put the test files into a checkout only when it's time to judge.

## Layout

```
<graders root>/
  <problem id>/
    grader.toml
    prompt.md            # the only text an agent ever gets
    <test files...>
```

`grader.toml`:

```toml
[problem]
title = "Inductee list is slow"
base_commit = "a1b2c3d"          # the old code: agents start from here

[grader]
files = [
  { src = "test_inductees.py", dest = "myapp/api/tests_specful_inductees.py" },
]
behaviour_tests = ["myapp.api.tests_specful_inductees.InducteeTests.test_01_fields"]
target_tests = ["myapp.api.tests_specful_inductees.InducteeTests.test_10_query_count"]
```

## Interface

```python
class GraderStore:
    def __init__(self, root: str | Path, project: Project): ...
    root: Path
    def problem_ids(self) -> list[str]: ...
    def load(self, problem_id: str) -> Grader: ...

@dataclass
class Grader:
    problem_id: str
    title: str
    base_commit: str
    files: list[GraderFile]
    behaviour_tests: list[str]
    target_tests: list[str]
    prompt: str
    def install(self, checkout: Path) -> list[Path]: ...
    def uninstall(self, checkout: Path) -> None: ...

@dataclass
class GraderFile:
    src: Path      # absolute, inside the problem folder
    dest: str      # relative POSIX path inside a checkout
```

## Rules

### The store

1. `GraderStore(...)` raises `GraderError` in either case:
   - `root` doesn't exist;
   - `root` and `project.path` overlap: they're the same folder, or one is
     inside the other. The answers must never sit inside the code agents
     work on.
2. A problem id must match `^[a-z0-9][a-z0-9-]*$`. `problem_ids()` returns,
   sorted, the names of folders directly under `root` that match this
   pattern and contain a `grader.toml`. Anything else is ignored.

### Loading a problem

3. `load` raises `GraderError` in each of these cases, without reading
   anything outside `root`:
   - the id doesn't match the pattern (for example `../x`);
   - the id is unknown;
   - `grader.toml` is invalid, or a required key is missing;
   - `prompt.md` is missing;
   - `behaviour_tests` or `target_tests` is empty;
   - a test id appears in both lists, or twice in one list;
   - a `src` file is missing or lies outside the problem folder;
   - a `dest` is absolute or contains a `..` part;
   - two files have the same `dest`.
4. **Leak check.** `load` also raises `GraderError` when `prompt.md` contains
   any of these, compared case-sensitively:
   - the method name (the last dotted part) of any test;
   - any `dest`;
   - the file name of any `src`.

   The error message names the leaked text.
5. `prompt` is the text of `prompt.md`, unchanged.

### Installing into a checkout

6. `install(checkout)` copies each `src` to `checkout/dest`, creating parent
   folders as needed. It returns the installed paths in `files` order.
7. If any `dest` already exists in the checkout, `install` raises
   `GraderError` and changes nothing: none of the files are copied. This
   catches an agent that created a file where the grader goes.
8. `uninstall(checkout)` removes the installed files. It also removes any
   parent folders that `install` created and that are now empty. Files that
   are already gone are fine.
