"""Memory: Cognee remembers what reviews learned (brief 9).

`cognee` is imported only inside CogneeMemory, so the rest of Specful imports
and tests without it. Every other function takes a `Memory`, so tests can pass
their own fake.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from pathlib import Path
import re
import sys
from typing import Any, Protocol

from specful._utils import AGENT_ENV_DENYLIST, load_toml_file
from specful.agents import Attempt
from specful.errors import SpecfulMemoryError
from specful.graders import Grader, leaked_strings, problem_folder
from specful.judge import Verdict
from specful.project import Project


KINDS = ("verdicts", "notes", "checkpoints")
MAX_FILE_BYTES = 64 * 1024
# Entire checkpoint ids: hex, or a 26-character ULID (Crockford base32).
_CHECKPOINT_RE = re.compile(r"^checkpoint: ([0-9a-f]{6,64}|[0-9A-HJKMNP-TV-Z]{26})$")
_LINE_BREAK_RE = re.compile(r"\r\n|\r|\n")
NO_ANSWER = "NONE"
RECALL_SYSTEM_PROMPT = (
    "Answer the question from the provided context in one or two short sentences. "
    "The context may hold Specful review lessons: in a '[specful lesson]' record "
    "with 'verdict: rejected', each '- ' line is a check the rejected attempt "
    "failed. "
    "If the context answers it only in part, say what the context does show. "
    f"Reply with exactly {NO_ANSWER} only when the context has nothing to do with "
    "the question."
)


class Memory(Protocol):
    def remember(self, text: str, dataset: str) -> None: ...
    def recall(self, query: str, datasets: list[str]) -> list[str]: ...
    def improve(self, text: str, dataset: str) -> None: ...
    def forget(self, dataset: str) -> None: ...


class CogneeMemory:
    """Memory backed by the cognee package (graph + vector index)."""

    def __init__(self, root: Path | None = None) -> None:
        # Cognee's session memory replays earlier answers to similar questions
        # (even across processes); Specful wants fresh answers from the graph.
        # (A CACHING line in .env still wins: Cognee lets .env override.)
        before = dict(os.environ)
        os.environ["CACHING"] = "false"
        if root is not None:
            # A project's own memory folder ([memory].root): Cognee reads
            # these at import; they are set again below for an earlier import.
            os.environ["SYSTEM_ROOT_DIRECTORY"] = str(root / "system")
            os.environ["DATA_ROOT_DIRECTORY"] = str(root / "data")
        try:
            import cognee  # noqa: PLC0415 - the only place cognee is imported
        except ImportError as exc:
            raise SpecfulMemoryError("cognee is not installed") from exc
        finally:
            # Importing cognee loads .env (the LLM key) into os.environ, even
            # when the import then fails. Agents started later in this
            # process must not inherit anything it, or Specful, added.
            AGENT_ENV_DENYLIST.update(
                name for name, value in os.environ.items() if before.get(name) != value
            )
        self._cognee = cognee
        if root is not None:
            cognee.config.system_root_directory(str(root / "system"))
            cognee.config.data_root_directory(str(root / "data"))
            # A new folder has no databases yet; setup creates them (and does
            # nothing when they already exist).
            from cognee.modules.engine.operations.setup import setup  # noqa: PLC0415

            self._call(setup)

    def _call(self, coro_factory) -> Any:
        # Cognee and LiteLLM sometimes print to stdout (e.g. LiteLLM's error
        # banner on a retried 503); keep stdout for Specful's own output.
        try:
            with contextlib.redirect_stdout(sys.stderr):
                return asyncio.run(coro_factory())
        except SpecfulMemoryError:
            raise
        except Exception as exc:  # noqa: BLE001 - re-raised with Cognee's message
            raise SpecfulMemoryError(str(exc) or type(exc).__name__) from exc

    async def _existing(self, names: list[str]) -> list[str]:
        """Cognee raises on unknown dataset names; keep only the ones it has."""
        found = {getattr(d, "name", None) for d in await self._cognee.datasets.list_datasets()}
        return [n for n in names if n in found]

    def remember(self, text: str, dataset: str) -> None:
        self._call(lambda: self._cognee.remember(text, dataset_name=dataset))

    def recall(self, query: str, datasets: list[str]) -> list[str]:
        async def go():
            names = await self._existing(list(datasets))
            if not names:
                return []
            return await self._cognee.recall(
                query, datasets=names, system_prompt=RECALL_SYSTEM_PROMPT
            )

        texts = [_result_text(r) for r in self._call(go) or []]
        # Cognee answers once per dataset; drop the datasets with nothing to say.
        return [t for t in texts if t.strip().rstrip(".").upper() != NO_ANSWER]

    def improve(self, text: str, dataset: str) -> None:
        async def go():
            await self._cognee.remember(text, dataset_name=dataset, self_improvement=False)
            await self._cognee.improve(dataset=dataset)

        self._call(go)

    def forget(self, dataset: str) -> None:
        async def go():
            if await self._existing([dataset]):
                await self._cognee.forget(dataset=dataset)

        self._call(go)


    def visualize(self, dataset: str, path: Path) -> bool:
        """Draw the dataset's knowledge graph as a self-contained HTML page.

        Returns False (and writes nothing) when the dataset does not exist yet.
        """
        async def go():
            if not await self._existing([dataset]):
                return False
            await self._cognee.visualize_graph(
                destination_file_path=str(path), dataset=dataset, full=True
            )
            return True

        return bool(self._call(go))


def _result_text(result: Any) -> str:
    if isinstance(result, str):
        return result
    for attr in ("text", "content", "answer"):
        value = getattr(result, attr, None)
        if isinstance(value, str) and value:
            return value
    if isinstance(result, dict):
        for key in ("text", "content", "answer"):
            if isinstance(result.get(key), str):
                return result[key]
    return str(result)


def dataset_name(project: Project, kind: str) -> str:
    if kind not in KINDS:
        raise SpecfulMemoryError(f"unknown memory kind: {kind!r}")
    return f"{project.name}-{kind}"


def check_leaks(grader: Grader, text: str) -> list[str]:
    """Grader details (method names, test ids, dests, src names) found in text."""
    return leaked_strings(text, grader.all_tests, grader.files, include_full_ids=True)



def load_hints(grader: Grader) -> dict[str, str]:
    """The optional [hints] table of grader.toml: public text per test id."""
    data = load_toml_file(problem_folder(grader) / "grader.toml", SpecfulMemoryError)
    table = data.get("hints")
    if table is None:
        return {}
    if not isinstance(table, dict):
        raise SpecfulMemoryError("[hints] must be a table")
    tests = set(grader.all_tests)
    hints: dict[str, str] = {}
    for test, hint in table.items():
        if test not in tests:
            raise SpecfulMemoryError("a hint names a test the grader does not have")
        if not isinstance(hint, str) or not hint.strip():
            raise SpecfulMemoryError("every hint must be a non-empty string")
        leaks = check_leaks(grader, hint)
        if leaks:
            raise SpecfulMemoryError(
                "a hint leaks grader details: " + ", ".join(repr(x) for x in leaks)
            )
        hints[test] = hint
    return hints


def lesson_text(grader: Grader, attempt: Attempt, verdict: Verdict,
                hints: dict[str, str]) -> str | None:
    """A short, leak-free lesson for one verdict; None for invalid-grader."""
    if verdict.verdict == "invalid-grader":
        return None
    lines = [
        f"[specful lesson] problem: {grader.problem_id} ({grader.title})",
        f"attempt: {attempt.id} (agent {attempt.agent})",
        f"verdict: {verdict.verdict}",
    ]
    if verdict.verdict == "accepted":
        lines.append(f"- accepted: changed {', '.join(attempt.changed_paths)}")
    elif verdict.verdict == "no-fix":
        lines.append("- the agent changed nothing")
    elif any(r.startswith("touched grader path:") for r in verdict.reasons):
        lines.append("- the agent created or changed a file reserved for the grader")
    else:
        seen: set[str] = set()
        for row in verdict.grid:
            if row.new == "pass" or row.new == "not-run":
                continue
            if row.test in hints:
                line = f"- {hints[row.test]}"
            elif row.kind == "behaviour":
                line = "- a hidden behaviour check failed"
            else:
                line = "- the fix did not reach the target"
            if line not in seen:
                seen.add(line)
                lines.append(line)
    return "\n".join(lines)


def remember_verdict(memory: Memory, project: Project, grader: Grader,
                     attempt: Attempt, verdict: Verdict) -> str | None:
    text = lesson_text(grader, attempt, verdict, load_hints(grader))
    if text is None:
        return None
    leaks = check_leaks(grader, text)
    if leaks:
        raise SpecfulMemoryError(
            "lesson leaks grader details: " + ", ".join(repr(x) for x in leaks)
        )
    memory.remember(text, dataset_name(project, "verdicts"))
    return text


def recall_query(grader: Grader) -> str:
    return (
        f"What should an agent know before fixing problem "
        f"{grader.problem_id}: {grader.title}?"
    )


def recall_lessons(memory: Memory, project: Project, grader: Grader) -> list[str]:
    """Recall once across all three datasets; drop leaks, blanks and repeats."""
    results = memory.recall(
        recall_query(grader), [dataset_name(project, kind) for kind in KINDS]
    )
    lessons: list[str] = []
    for result in results or []:
        if not isinstance(result, str):
            continue
        text = result.strip()
        if text and text not in lessons and not check_leaks(grader, text):
            lessons.append(text)
    return lessons


def build_prompt(grader: Grader, lessons: list[str]) -> str:
    if not lessons:
        return grader.prompt
    prompt = grader.prompt.rstrip() + "\n\n## Lessons from earlier reviews\n\n"
    prompt += "".join(f"- {_LINE_BREAK_RE.sub(' ', lesson)}\n" for lesson in lessons)
    leaks = check_leaks(grader, prompt)
    if leaks:
        raise SpecfulMemoryError(
            "prompt leaks grader details: " + ", ".join(repr(x) for x in leaks)
        )
    return prompt


def remember_file(memory: Memory, project: Project, kind: str, path: str | Path) -> str:
    """Store a note or an Entire checkpoint excerpt; returns the stored text."""
    dataset = dataset_name(project, kind)
    if kind == "verdicts":
        raise SpecfulMemoryError("verdicts are remembered by run, not from files")
    file = Path(path)
    try:
        size = file.stat().st_size
    except OSError as exc:
        raise SpecfulMemoryError(f"cannot read {file}: {exc}") from exc
    if size > MAX_FILE_BYTES:
        raise SpecfulMemoryError(f"{file.name} is over 64 KiB; keep sources small")
    try:
        text = file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise SpecfulMemoryError(f"cannot read {file}: {exc}") from exc
    if kind == "checkpoints":
        first = text.splitlines()[0] if text else ""
        if not _CHECKPOINT_RE.match(first):
            raise SpecfulMemoryError(
                "a checkpoint file must start with the line 'checkpoint: <id>'"
            )
    stored = f"Source: {file.name}\n\n{text}"
    memory.remember(stored, dataset)
    return stored
