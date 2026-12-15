"""Tests for specful.memory and the memory commands (brief 9). Offline: a fake Memory."""

from __future__ import annotations

from dataclasses import replace
import os
from pathlib import Path
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

from specful.agents import Attempt
from specful.errors import SpecfulMemoryError
from specful.graders import GraderStore
from specful.judge import GridRow, Verdict
from specful.memory import (
    CogneeMemory, build_prompt, check_leaks, dataset_name, lesson_text, load_hints,
    recall_lessons, remember_file, remember_verdict,
)
from specful.project import load_project

from tests._helpers import (
    APP_FAST, APP_FAST_BROKEN, BEHAVIOUR, TARGET, agent_script, make_graders, make_repo,
    snapshot, write_config,
)
from tests.test_cli import FakeMemory, run_cli
from tests.test_judge import writer

HINT = "Members with equal points must keep their original order."
HINTS_TOML = f'\n[hints]\n"{BEHAVIOUR[1]}" = "{HINT}"\n'


class MemoryFunctionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        repo, commit = make_repo(self.root)
        self.graders = make_graders(self.root, commit, extra_toml=HINTS_TOML)
        self.project = load_project(write_config(self.root, repo, self.graders))
        self.grader = GraderStore(self.graders, self.project).load("slow-board")
        self.attempt = Attempt(
            id="slow-board-x-1", problem_id="slow-board", agent="x", status="finished",
            exit_code=0, duration_seconds=1.0, started_at="2026-12-15T00:00:00Z",
            sandbox_path=self.root / "sb", transcript_path=self.root / "t.log",
            changed_paths=["myapp/board.py", "myapp/util.py"], diff="",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _verdict(self, verdict: str, news: list[str], reasons: list[str] | None = None) -> Verdict:
        tests = [(t, "behaviour") for t in BEHAVIOUR] + [(t, "target") for t in TARGET]
        olds = ["pass", "pass", "fail"]
        grid = [GridRow(t, k, o, n) for (t, k), o, n in zip(tests, olds, news)]
        return Verdict(self.attempt.id, verdict, reasons or [], grid, {}, "2026-12-15T00:00:00Z")

    def test_dataset_name(self) -> None:
        self.assertEqual(dataset_name(self.project, "notes"), "demo-notes")
        with self.assertRaises(SpecfulMemoryError):
            dataset_name(self.project, "secrets")

    def test_check_leaks_order(self) -> None:
        text = f"{BEHAVIOUR[0]} and myapp/tests_hidden.py and test_board.py"
        self.assertEqual(check_leaks(self.grader, text), [
            "test_01_order", BEHAVIOUR[0], "myapp/tests_hidden.py", "test_board.py"])
        self.assertEqual(check_leaks(self.grader, "nothing here"), [])

    def test_load_hints(self) -> None:
        self.assertEqual(load_hints(self.grader), {BEHAVIOUR[1]: HINT})
        toml = self.graders / "slow-board" / "grader.toml"
        base = toml.read_text().split("[hints]")[0]
        for bad in (
            '[hints]\n"myapp.x.Y.test_z" = "unknown test"\n',
            f'[hints]\n"{BEHAVIOUR[1]}" = ""\n',
            f'[hints]\n"{BEHAVIOUR[1]}" = "see test_02_ties"\n',
        ):
            with self.subTest(bad=bad):
                toml.write_text(base + bad)
                with self.assertRaises(SpecfulMemoryError):
                    load_hints(self.grader)
        toml.write_text(base)
        self.assertEqual(load_hints(self.grader), {})

    def test_lesson_text(self) -> None:
        head = ("[specful lesson] problem: slow-board (Leaderboard is slow)\n"
                "attempt: slow-board-x-1 (agent x)\n")
        hints = {BEHAVIOUR[1]: HINT}
        cases = [
            (self._verdict("accepted", ["pass"] * 3),
             "verdict: accepted\n- accepted: changed myapp/board.py, myapp/util.py"),
            (self._verdict("no-fix", ["not-run"] * 3), "verdict: no-fix\n- the agent changed nothing"),
            (self._verdict("rejected", ["not-run"] * 3, ["touched grader path: a", "touched grader path: b"]),
             "verdict: rejected\n- the agent created or changed a file reserved for the grader"),
            (self._verdict("rejected", ["error", "fail", "fail"]),
             f"verdict: rejected\n- a hidden behaviour check failed\n- {HINT}\n- the fix did not reach the target"),
            (self._verdict("rejected", ["fail", "pass", "pass"]),
             "verdict: rejected\n- a hidden behaviour check failed"),
        ]
        for verdict, tail in cases:
            with self.subTest(tail=tail):
                self.assertEqual(lesson_text(self.grader, self.attempt, verdict, hints), head + tail)
        dup = replace(self.grader, behaviour_tests=BEHAVIOUR)
        both_fail = self._verdict("rejected", ["fail", "fail", "pass"])
        self.assertEqual(
            lesson_text(dup, self.attempt, both_fail, {}).count("hidden behaviour"), 1)
        self.assertIsNone(lesson_text(self.grader, self.attempt,
                                      self._verdict("invalid-grader", []), hints))

    def test_remember_verdict(self) -> None:
        memory = FakeMemory()
        text = remember_verdict(memory, self.project, self.grader, self.attempt,
                                self._verdict("rejected", ["pass", "fail", "pass"]))
        self.assertIn(HINT, text)
        self.assertEqual(memory.data, {"demo-verdicts": [text]})
        leaky = replace(self.attempt, changed_paths=["test_board.py"])
        with self.assertRaises(SpecfulMemoryError):
            remember_verdict(memory, self.project, self.grader, leaky,
                             self._verdict("accepted", ["pass"] * 3))
        self.assertEqual(len(memory.data["demo-verdicts"]), 1)

    def test_recall_and_build_prompt(self) -> None:
        memory = FakeMemory()
        memory.data = {
            "demo-verdicts": ["  keep order\nof ties  ", "", "keep order\nof ties", f"{BEHAVIOUR[0]} failed"],
            "demo-notes": ["notes say: cache wisely"],
        }
        lessons = recall_lessons(memory, self.project, self.grader)
        self.assertEqual(lessons, ["keep order\nof ties", "notes say: cache wisely"])
        self.assertEqual(memory.calls[0], (
            "recall",
            "What should an agent know before fixing problem slow-board: Leaderboard is slow?",
            ("demo-verdicts", "demo-notes", "demo-checkpoints"),
        ))
        prompt = build_prompt(self.grader, lessons)
        self.assertEqual(prompt, self.grader.prompt.rstrip() +
                         "\n\n## Lessons from earlier reviews\n\n"
                         "- keep order of ties\n- notes say: cache wisely\n")
        self.assertEqual(build_prompt(self.grader, []), self.grader.prompt)
        with self.assertRaises(SpecfulMemoryError):
            build_prompt(self.grader, ["see test_board.py"])

    def test_remember_file(self) -> None:
        memory = FakeMemory()
        note = self.root / "incident.md"
        note.write_text("Caching once broke ordering.\n")
        self.assertEqual(remember_file(memory, self.project, "notes", note),
                         "Source: incident.md\n\nCaching once broke ordering.\n")
        cp = self.root / "cp.md"
        cp.write_text("checkpoint: 1a2b3c4d\n\nWe chose hidden graders.\n")
        remember_file(memory, self.project, "checkpoints", cp)
        cp.write_text("checkpoint: 01M9XNGRDQS5GBSAWFMK2ESK52\n\nWhy hidden graders.\n")
        remember_file(memory, self.project, "checkpoints", cp)  # Entire ULID
        self.assertEqual(len(memory.data["demo-checkpoints"]), 2)
        bad = self.root / "bad.md"
        big = self.root / "big.md"
        big.write_text("x" * (64 * 1024 + 1))
        for kind, path, body in (
            ("checkpoints", bad, "no header\n"),
            ("checkpoints", bad, "checkpoint: XYZ\n"),
            ("checkpoints", bad, "checkpoint: 01m9xngrdqs5gbsawfmk2esk52\n"),
            ("checkpoints", bad, "checkpoint: 01M9XNGRDQS5GBSAWFMK2ESK5I\n"),
            ("verdicts", note, None),
            ("notes", big, None),
            ("notes", self.root / "missing.md", None),
        ):
            if body is not None:
                path.write_text(body)
            with self.subTest(kind=kind, body=body), self.assertRaises(SpecfulMemoryError):
                remember_file(memory, self.project, kind, path)
        self.assertEqual(len(memory.data["demo-checkpoints"]), 2)

    def test_cognee_env_is_kept_from_agents(self) -> None:
        """Importing cognee loads .env into os.environ; those names are denylisted."""
        from specful._utils import AGENT_ENV_DENYLIST
        with tempfile.TemporaryDirectory() as fake:
            Path(fake, "cognee.py").write_text("import os\nos.environ['FAKE_LLM_API_KEY'] = 'k'\n")
            with mock.patch.dict(sys.modules), mock.patch.object(sys, "path", [fake, *sys.path]), \
                    mock.patch.dict(os.environ), \
                    mock.patch("specful.memory.AGENT_ENV_DENYLIST", set()) as deny:
                sys.modules.pop("cognee", None)
                os.environ["CACHING"] = "true"  # forced off anyway
                CogneeMemory()
                self.assertEqual(os.environ["CACHING"], "false")
                self.assertIn("FAKE_LLM_API_KEY", deny)
                self.assertIn("CACHING", deny)
        self.assertNotIn("FAKE_LLM_API_KEY", AGENT_ENV_DENYLIST)

    def test_failed_import_still_records_loaded_env(self) -> None:
        with tempfile.TemporaryDirectory() as fake:
            Path(fake, "cognee.py").write_text(
                "import os\nos.environ['HALF_LOADED_KEY'] = 'k'\nimport no_such_module_xyz\n")
            with mock.patch.dict(sys.modules), mock.patch.object(sys, "path", [fake, *sys.path]), \
                    mock.patch.dict(os.environ), \
                    mock.patch("specful.memory.AGENT_ENV_DENYLIST", set()) as deny:
                sys.modules.pop("cognee", None)
                with self.assertRaises(SpecfulMemoryError):
                    CogneeMemory()
                self.assertIn("HALF_LOADED_KEY", deny)

    def test_cognee_missing(self) -> None:
        with mock.patch.dict(sys.modules, {"cognee": None}):
            with self.assertRaises(SpecfulMemoryError) as ctx:
                CogneeMemory()
        self.assertEqual(str(ctx.exception), "cognee is not installed")


class MemoryCliTests(unittest.TestCase):
    """The demo story: rejected, restart, lesson recalled, accepted."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.repo, commit = make_repo(self.root)
        make_graders(self.root, commit, extra_toml=HINTS_TOML)
        # The "agent" fixes the speed, and keeps tie order only if the prompt says so.
        smart = agent_script(self.root, "smart", textwrap.dedent(f'''
            import sys
            prompt = sys.argv[1]
            source = {APP_FAST!r} if "original order" in prompt else {APP_FAST_BROKEN!r}
            ''') + writer("PLACEHOLDER").replace("'PLACEHOLDER'", "source"))
        agents = f'[agents.smart]\ncommand = ["{sys.executable}", "{smart}", "{{prompt}}"]\n'
        self.cfg = str(write_config(self.root, self.repo, self.root / "graders", agents))
        self.memory = FakeMemory()
        self.before = snapshot(self.repo)

    def tearDown(self) -> None:
        self.assertEqual(snapshot(self.repo), self.before)
        self._tmp.cleanup()

    def cli(self, *argv: str) -> tuple[int, str, str]:
        return run_cli(["--config", self.cfg, *argv], self.memory)

    def test_memory_turns_rejection_into_acceptance(self) -> None:
        self.assertEqual(self.cli("validate", "slow-board")[0], 0)
        code, out, _ = self.cli("run", "slow-board", "--agents", "smart")
        self.assertEqual(out, "lessons recalled: 0\nslow-board-smart-1 finished rejected\n")
        lesson = self.memory.data["demo-verdicts"][0]
        self.assertIn(HINT, lesson)
        self.assertEqual(check_leaks(GraderStore(self.root / "graders",
                                                 load_project(self.cfg)).load("slow-board"),
                                     lesson), [])

        code, out, _ = self.cli("run", "slow-board", "--agents", "smart")
        self.assertEqual(out, "lessons recalled: 1\nslow-board-smart-2 finished accepted\n")
        code, prompt, _ = self.cli("show", "slow-board-smart-2", "--prompt")
        self.assertIn("## Lessons from earlier reviews", prompt)
        self.assertIn(HINT, prompt)

        code, out, _ = self.cli("ask", "why was the first fix rejected?")
        self.assertIn("verdict: rejected", out)
        code, out, _ = self.cli("ask", "anything", "--json")
        self.assertEqual(len(__import__("json").loads(out)), 2)

    def test_remember_feedback_forget(self) -> None:
        note = self.root / "incident.md"
        note.write_text("Ties must keep order.\x1b[2J\n")
        self.assertEqual(self.cli("remember", "notes", str(note))[1], "remembered notes: incident.md\n")
        code, out, _ = self.cli("ask", "ties?")
        self.assertNotIn("\x1b", out)
        self.assertIn("Source: incident.md", out)

        self.cli("validate", "slow-board")
        self.cli("run", "slow-board", "--agents", "smart")
        code, out, _ = self.cli("feedback", "slow-board-smart-1", "Tie order is part of the API.")
        self.assertEqual((code, out), (0, "feedback saved\n"))
        self.assertEqual(self.memory.data["demo-verdicts"][-1],
                         "[specful feedback] problem: slow-board\n"
                         "attempt: slow-board-smart-1 (agent smart)\n"
                         "Tie order is part of the API.")
        code, _, err = self.cli("feedback", "slow-board-smart-1", "see test_02_ties")
        self.assertEqual(code, 2)
        self.assertIn("test_02_ties", err)

        code, _, err = self.cli("forget", "notes")
        self.assertEqual((code, err), (2, "error: add --yes to forget demo-notes\n"))
        self.assertEqual(self.cli("forget", "notes", "--yes")[1], "forgot demo-notes\n")
        self.assertNotIn("demo-notes", self.memory.data)
        self.assertEqual(self.cli("ask", "ties?")[1].count("Source:"), 0)

    def test_memory_errors_exit_2(self) -> None:
        class Broken(FakeMemory):
            def recall(self, query, datasets):
                raise SpecfulMemoryError("cognee is down")
        self.memory = Broken()
        self.cli("validate", "slow-board")
        code, _, err = self.cli("run", "slow-board", "--agents", "smart")
        self.assertEqual((code, err), (2, "error: cognee is down\n"))


if __name__ == "__main__":
    unittest.main()
