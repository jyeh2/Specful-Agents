# 3. Sandboxes

**Module:** `specful/sandbox.py`. **Error:** `SandboxError`.

## Goal

Give every validation run and every agent attempt its own fresh checkout of
the target at a given commit. The real checkout is never touched, and a
failed step leaves nothing behind.

## Interface

```python
create_sandbox(project: Project, base_commit: str, work_dir: str | Path,
               name: str) -> Sandbox

@dataclass
class Sandbox:
    name: str
    path: Path            # work_dir / "sandboxes" / name, resolved
    base_commit: str      # full 40-character commit id
    project: Project
    def changed_paths(self) -> list[str]: ...
    def diff(self) -> str: ...
    def destroy(self) -> None: ...
```

## Rules

### Creating a sandbox

1. `name` must match `^[a-z0-9][a-z0-9-]*$`.
2. `create_sandbox` raises `SandboxError` in each of these cases:
   - `name` is invalid;
   - `work_dir / "sandboxes" / name` already exists;
   - `work_dir` is the project folder or inside it;
   - `base_commit` isn't a commit in the project.
3. The sandbox is a git worktree of the project, with no branch (detached) at
   `base_commit`. `base_commit` may be given short; the field holds the full
   id.
4. Each `copy_untracked` entry (a file or a folder) is copied from the
   project into the sandbox. A missing entry is a `SandboxError`.
5. **Stop on the first failure.** If any step of creation fails, stop
   straight away and run no later step. Remove whatever was made (the folder
   and the git worktree registration), then raise `SandboxError`.
6. **The real checkout never changes.** After creating, diffing or
   destroying a sandbox, whether it succeeds or fails, all of these are the
   same as before:
   - the project's HEAD commit;
   - its current branch;
   - its `git status --porcelain` output.

### Reading changes

7. `changed_paths()` returns, sorted, the relative POSIX paths of every file
   that was added, changed or deleted since `base_commit`.
   - New untracked files count.
   - Files git ignores don't count.
   - Paths under `copy_untracked` don't count.
8. `diff()` returns a unified diff (`git diff` format) of the same changes
   against `base_commit`. New files appear as added, and deleted files as
   deleted. It returns an empty string when there are no changes.
9. Neither method changes any file in the sandbox. Git's index may be used
   internally, but it must look the same afterwards.

### Destroying

10. `destroy()` removes the sandbox folder and its worktree registration
    (`git worktree list` no longer shows it).
11. Calling `destroy()` a second time does nothing and raises nothing.
