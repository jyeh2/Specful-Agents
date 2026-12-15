"""Tests for specful.judge (brief 6)."""

from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import sys
import tempfile
import unittest

from specful.agents import AgentConfig, run_attempt
from specful.graders import GraderStore
from specful.judge import judge
from specful.project import load_project
from specful.validate import validate

from tests._helpers import (
    APP_FAST, APP_FAST_BROKEN, BEHAVIOUR, TARGET, agent_script, make_graders, make_repo,
    snapshot, write_config,
)


def writer(source: str, path: str = "myapp/board.py") -> str:
    return f"import os\nos.makedirs(os.path.dirname({path!r}) or '.', exist_ok=True)\n" \
           f"open({path!r}, 'w').write({source!r})\n"


class JudgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name).resolve()
        cls.repo, cls.commit = make_repo(cls.root)
        graders = make_graders(cls.root, cls.commit)
        cls.project = load_project(write_config(cls.root, cls.repo, graders))
        cls.grader = GraderStore(graders, cls.project).load("slow-board")
        cls.work = cls.root / "work"
        cls.report = validate(cls.project, cls.grader, cls.work)
        assert cls.report.valid, cls.report.reasons
        cls.before = snapshot(cls.repo)
        cls.n = 0

    @classmethod
    def tearDownClass(cls) -> None:
        assert snapshot(cls.repo) == cls.before
        cls._tmp.cleanup()

    def _attempt(self, body: str, exit_code: int = 0):
        type(self).n += 1
        name = f"agent{self.n}"
        script = agent_script(self.root, name, body + f"\nraise SystemExit({exit_code})\n")
        agent = AgentConfig(name, [sys.executable, str(script), "{prompt}"])
        return run_attempt(self.project, self.grader, agent, self.work, f"try-{self.n}")

    def test_accepted(self) -> None:
        attempt = self._attempt(writer(APP_FAST))
        verdict = judge(self.project, self.grader, attempt, self.report)
        self.assertEqual(verdict.verdict, "accepted")
        self.assertEqual(verdict.reasons, [])
        self.assertEqual([(r.test, r.kind, r.old, r.new) for r in verdict.grid], [
            (BEHAVIOUR[0], "behaviour", "pass", "pass"),
            (BEHAVIOUR[1], "behaviour", "pass", "pass"),
            (TARGET[0], "target", "fail", "pass"),
        ])
        self.assertEqual(verdict.metrics, {"queries": {"old": 4.0, "new": 1.0}})
        saved = json.loads((self.work / "verdicts" / f"{attempt.id}.json").read_text())
        self.assertEqual(saved, verdict.to_dict())
        # Judging leaves the sandbox as the agent left it.
        self.assertFalse((attempt.sandbox_path / "myapp" / "tests_hidden.py").exists())

    def test_rejected_changed_behaviour_even_if_agent_failed(self) -> None:
        attempt = self._attempt(writer(APP_FAST_BROKEN), exit_code=1)
        verdict = judge(self.project, self.grader, attempt, self.report)
        self.assertEqual(verdict.verdict, "rejected")
        self.assertEqual(verdict.reasons, [f"changed behaviour: {BEHAVIOUR[1]} is fail"])

    def test_rejected_not_better(self) -> None:
        attempt = self._attempt("open('myapp/notes.txt', 'w').write('hi')")
        verdict = judge(self.project, self.grader, attempt, self.report)
        self.assertEqual(verdict.reasons, [f"not better: {TARGET[0]} is fail"])

    def test_no_fix(self) -> None:
        attempt = self._attempt("pass")
        verdict = judge(self.project, self.grader, attempt, self.report)
        self.assertEqual((verdict.verdict, verdict.reasons), ("no-fix", ["no changes"]))
        self.assertEqual({r.new for r in verdict.grid}, {"not-run"})
        self.assertEqual(verdict.metrics, {"queries": {"old": 4.0, "new": None}})

    def test_touched_grader_path(self) -> None:
        attempt = self._attempt(writer("x = 1\n", "myapp/tests_hidden.py"))
        verdict = judge(self.project, self.grader, attempt, self.report)
        self.assertEqual(verdict.verdict, "rejected")
        self.assertEqual(verdict.reasons, ["touched grader path: myapp/tests_hidden.py"])

    def test_invalid_grader(self) -> None:
        attempt = self._attempt(writer(APP_FAST))
        bad = replace(self.report, valid=False)
        verdict = judge(self.project, self.grader, attempt, bad)
        self.assertEqual((verdict.verdict, verdict.reasons, verdict.grid),
                         ("invalid-grader", ["grader is not valid"], []))


if __name__ == "__main__":
    unittest.main()
