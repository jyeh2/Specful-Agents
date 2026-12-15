# 9. Memory: Cognee remembers what reviews learned

**Module:** `specful/memory.py`. **Error:** `SpecfulMemoryError` (not
`MemoryError`, which Python already has).
**Builds on:** briefs 1–7. It amends briefs 5 and 7 where noted below.

## Goal

Specful forgets everything between runs today. Every agent makes the same
mistake again, and nobody can ask why a fix was rejected last week. This
brief gives Specful a long-term memory in Cognee (a knowledge graph plus a
vector index):

1. **Remember:** after each judged attempt, store a short *lesson*: what the
   agent did and why the judge accepted or rejected it. People also load
   notes (incident notes, review standards) and Entire checkpoint excerpts.
2. **Recall at runtime:** before agents start, recall the lessons for this
   problem and add them to the prompt. The next agent is warned about the
   mistake the last one made.
3. **Learn:** a person's feedback on a verdict goes back into memory.
4. **Ask:** anyone can ask the memory a question, such as "why was the
   opencode fix rejected?" or "why did we choose hidden graders?".

The demo depends on this: run 1 is rejected; after a restart, run 2 gets the
lesson from memory and passes. Without Cognee, Specful has nothing to
recall, and that is the point.

**The hidden-grader rule still holds.** Memory is fed into agent prompts, so
nothing that names a hidden test may ever reach memory or a prompt (rule 4).

## Datasets

One Cognee dataset per kind of memory, prefixed with the project name so two
projects never share memories:

| Dataset | Holds | Written by |
|---|---|---|
| `<project>-verdicts` | One lesson per judged attempt, plus feedback | `run`, `feedback` |
| `<project>-notes` | Incident notes, review standards, other sample docs | `remember notes <file>` |
| `<project>-checkpoints` | Entire `checkpoint explain` excerpts | `remember checkpoint <file>` |

## Interface

```python
class Memory(Protocol):
    def remember(self, text: str, dataset: str) -> None: ...
    def recall(self, query: str, datasets: list[str]) -> list[str]: ...
    def improve(self, text: str, dataset: str) -> None: ...
    def forget(self, dataset: str) -> None: ...

class CogneeMemory:                 # implements Memory with the cognee package
    def __init__(self): ...

KINDS = ("verdicts", "notes", "checkpoints")
dataset_name(project: Project, kind: str) -> str

load_hints(grader: Grader) -> dict[str, str]
check_leaks(grader: Grader, text: str) -> list[str]
lesson_text(grader: Grader, attempt: Attempt, verdict: Verdict,
            hints: dict[str, str]) -> str | None
remember_verdict(memory: Memory, project: Project, grader: Grader,
                 attempt: Attempt, verdict: Verdict) -> str | None
recall_lessons(memory: Memory, project: Project, grader: Grader) -> list[str]
build_prompt(grader: Grader, lessons: list[str]) -> str
remember_file(memory: Memory, project: Project, kind: str, path: str | Path) -> str
```

## Rules

### Backends

1. `CogneeMemory` is the only real backend. It calls Cognee's `remember`,
   `recall`, `improve` and `forget` (check the exact signatures against
   docs.cognee.ai; Cognee's functions are async, so wrap each call in
   `asyncio.run`). It never reads, prints or logs the LLM key; Cognee reads
   it from `.env` itself.
   - If the `cognee` package can't be imported, `CogneeMemory()` raises
     `SpecfulMemoryError("cognee is not installed")`.
   - Any exception from Cognee is re-raised as `SpecfulMemoryError` with the
     original message.
2. Every other function takes a `Memory`, so tests pass their own fake.
   There is no built-in fallback backend: Specful without Cognee has no
   memory.
3. `dataset_name(project, kind)` returns `f"{project.name}-{kind}"`. An
   unknown kind raises `SpecfulMemoryError`.

### The leak guard

4. `check_leaks(grader, text)` returns the leaked strings, in the order the
   checks below find them, or `[]`. It uses the same checks as brief 2,
   rule 4, compared case-sensitively:
   - the method name (last dotted part) of any test;
   - any full test id;
   - any `dest`;
   - the file name of any `src`.

   **Nothing goes into memory or a prompt without passing this check**
   (rules 7, 9, 10 and 13).

### Hints

5. A grader may give a public *hint* for a test: what a person would tell
   the agent once it has failed, without naming the test. Hints live in an
   optional `[hints]` table in `grader.toml`, keyed by full test id:

   ```toml
   [hints]
   "myapp.api.tests_specful_inductees.InducteeTests.test_01_fields" = "Keep every field in the response, in the same order."
   ```

   `load_hints(grader)` reads that table from the problem's `grader.toml`.
   It returns `{}` when there's no table. It raises `SpecfulMemoryError`
   when a key isn't one of the grader's tests, a value isn't a non-empty
   string, or a hint fails the leak check (the message names the leak).

### Lessons

6. `lesson_text` returns None for an `invalid-grader` verdict. Otherwise it
   returns these lines, joined with `\n`:

   ```
   [specful lesson] problem: <problem id> (<title>)
   attempt: <attempt id> (agent <agent>)
   verdict: <verdict>
   - <one line per reason, see below>
   ```

   The reason lines, in this order:

   | Verdict | Lines |
   |---|---|
   | `accepted` | `- accepted: changed <comma-separated changed_paths>` |
   | `no-fix` | `- the agent changed nothing` |
   | `rejected` because a grader path was touched (brief 6, rule 1c) | `- the agent created or changed a file reserved for the grader` (once) |
   | `rejected` with test failures | one line per failing test in grid order: `- <hint>` if the test has a hint; otherwise `- a hidden behaviour check failed` for a behaviour test, or `- the fix did not reach the target` for a target test. Duplicate lines are written once. |

   Test ids and statuses from `verdict.reasons` are never copied into the
   lesson.
7. `remember_verdict` builds the lesson, runs the leak check on it, and
   stores it in the `verdicts` dataset. It returns the stored text, or None
   when `lesson_text` returned None. A leak raises `SpecfulMemoryError` and
   stores nothing.

### Recall and the prompt

8. `recall_lessons` calls `memory.recall` once, with the query
   `f"What should an agent know before fixing problem {grader.problem_id}: {grader.title}?"`
   and the datasets `verdicts`, `notes` and `checkpoints`, in that order.
9. It drops every result that fails the leak check, or that is empty after
   stripping, and returns the rest stripped, in order, without duplicates.
   (Recall answers are written by an LLM over everything in memory, so they
   are checked again here.)
10. `build_prompt(grader, lessons)`:
    - with no lessons, returns `grader.prompt` unchanged;
    - otherwise returns `grader.prompt` with its trailing whitespace
      removed, then `\n\n## Lessons from earlier reviews\n\n`, then one
      `- <lesson>` line per lesson, each lesson's own line breaks replaced
      by single spaces, ending with `\n`;
    - raises `SpecfulMemoryError` if the result fails the leak check
      (a final guard; rule 9 should already have caught it).

### Loading notes and checkpoints

11. `remember_file(memory, project, kind, path)` stores a file's text in the
    `notes` or `checkpoints` dataset and returns the stored text. `kind`
    `verdicts` raises `SpecfulMemoryError`.
    - Stored text is `Source: <file name>\n\n<file text>`.
    - A `checkpoints` file must start with the line `checkpoint: <id>`,
      where id matches `^[0-9a-f]{6,64}$` (a hex id) or
      `^[0-9A-HJKMNP-TV-Z]{26}$` (a 26-character ULID, the form Entire
      uses for newer checkpoints, for example `01M9XNGRDQS5GBSAWFMK2ESK52`;
      amended 2026-12-15); otherwise it raises `SpecfulMemoryError` and
      stores nothing. This keeps every checkpoint memory traceable back to
      `entire checkpoint explain <id>`.
    - Files over 64 KiB raise `SpecfulMemoryError` (keep sources small).

### Command line (amends brief 7)

12. `main(argv=None, memory=None)`. Commands that need memory use `memory`
    when given, and otherwise create `CogneeMemory()`. A
    `SpecfulMemoryError` prints `error: <message>` and exits with 2, like
    any other error.
13. **`run` uses memory** (replaces brief 7, rule 9's middle steps):
    1. load hints (rule 5) and recall lessons (rule 8);
    2. build the prompt (rule 10) and give it to every agent
       (`run_attempts(..., prompt=...)`, brief 5);
    3. after judging, remember each verdict (rule 7).

    Before the attempt lines it prints `lessons recalled: <n>`. Each
    attempt's prompt is saved at `work_dir/prompts/<attempt id>.md`.
14. `show <attempt id> --prompt` prints that saved prompt exactly, so anyone
    can see which memories reached the agent. Nothing else is printed.
15. `remember notes <file>` and `remember checkpoint <file>` call
    `remember_file` and print `remembered <kind>: <file name>`.
16. `ask "<question>"` calls `memory.recall(question, <all three datasets>)`
    and prints each result, separated by a blank line, or `no memories`.
    It accepts `--json` (a list of strings). Control characters are printed
    as `?`, as in brief 7, rule 16.
17. `feedback <attempt id> "<note>"` stores, with `memory.improve` in the
    `verdicts` dataset:

    ```
    [specful feedback] problem: <problem id>
    attempt: <attempt id> (agent <agent>)
    <note>
    ```

    The note must pass the leak check for the attempt's grader. It prints
    `feedback saved`.
18. `forget <kind> --yes` calls `memory.forget` on that dataset and prints
    `forgot <dataset>`. Without `--yes` it prints
    `error: add --yes to forget <dataset>` and exits with 2.

## Not in this brief

- Ontology grounding and the Cognee MCP server (bonus criteria; later).
- Running `entire` from Specful. Checkpoint excerpts are made by hand with
  `entire checkpoint explain <id>`, checked for private material, and loaded
  with `remember checkpoint`.
