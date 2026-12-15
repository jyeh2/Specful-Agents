checkpoint: 01M9XNPS8V8VH9YRBH0N332FJ5

# Entire Decision Checkpoint Excerpt: Core & Cognee Memory Build

Session: f33c2d7b-a301-450d-8629-ba21bf6f3123
Created: 2026-12-15 20:18:39
Files changed: specful/cli.py, specful/graders.py, specful/memory.py, specful/validate.py, tests/test_memory.py

## Key Architectural & Governance Decisions
1. **Hidden-grader isolation & leak guard (`specful/graders.py`, `specful/memory.py`):**
   - Hidden grader files live outside the target project and are only installed into an isolated git-worktree sandbox during validation or judging, then uninstalled immediately after.
   - Lessons stored in Cognee come strictly from public `[hints]` in `grader.toml` (or generic failure categories), never from hidden test method names, full test IDs, or grader file paths.
   - `check_leaks` validates hints, stored lessons, recalled memories, and final agent prompts before anything reaches an agent or memory.
2. **Cognee memory backend (`specful/memory.py`):**
   - `CogneeMemory` is the sole place `cognee` is imported, keeping the rest of `specful/` standard-library-only and testable with an in-memory fake `Memory`.
   - Three project-scoped datasets are used: `<project>-verdicts`, `<project>-notes`, and `<project>-checkpoints`.
   - `CogneeMemory._existing()` filters out datasets not yet created in Cognee before calling `cognee.recall`, and `improve()` stores feedback via `remember(..., self_improvement=False)` followed by `cognee.improve(dataset=...)`.
3. **Traceable checkpoint provenance (`remember_file`):**
   - Checkpoint excerpts loaded with `specful remember checkpoint` must start with `checkpoint: <id>` on line 1 and stay under 64 KiB so every architectural memory remains traceable to `entire checkpoint explain <id>`.
