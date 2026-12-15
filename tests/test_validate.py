"""Tests for specful.validate (brief 4)."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from specful.graders import GraderStore
from specful.project import load_project
from specful.validate import load_report, validate

from tests._helpers import (
    APP_FAST, BEHAVIOUR, TARGET, git, make_graders, make_repo, snapshot, write_config,
)


class ValidateTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.repo, self.commit = make_repo(self.root)
        self.graders = make_graders(self.root, self.commit[:7])
        self.project = load_project(write_config(self.root, self.repo, self.graders))
        self.store = GraderStore(self.graders, self.project)
        self.work = self.root / "work"
        self.before = snapshot(self.repo)

    def tearDown(self) -> None:
        self.assertEqual(snapshot(self.repo), self.before)
        self._tmp.cleanup()

    def test_valid_grader(self) -> None:
        self.assertIsNone(load_report(self.graders, "slow-board"))
        report = validate(self.project, self.store.load("slow-board"), self.work)
        self.assertTrue(report.valid, report.reasons)
        self.assertEqual(report.base_commit, self.commit)
        self.assertEqual(set(report.results), set(BEHAVIOUR + TARGET))
        self.assertEqual(report.reasons, [])
        self.assertEqual(report.metrics, {"queries": 4.0})
        self.assertTrue(report.checked_at.endswith("Z"))
        self.assertEqual(load_report(self.graders, "slow-board"), report)
        self.assertEqual(list((self.work / "sandboxes").iterdir()), [])

    def test_invalid_grader_reasons(self) -> None:
        (self.repo / "myapp" / "board.py").write_text(APP_FAST)
        git(self.repo, "commit", "-qam", "already fast")
        self.before = snapshot(self.repo)
        grader = self.store.load("slow-board")
        grader.base_commit = "HEAD"
        grader.behaviour_tests = BEHAVIOUR + ["myapp.tests_hidden.BoardTests.test_99_nope"]
        report = validate(self.project, grader, self.work)
        self.assertFalse(report.valid)
        self.assertEqual(report.reasons, [
            "behaviour test myapp.tests_hidden.BoardTests.test_99_nope is missing on old code (must pass)",
            f"target test {TARGET[0]} is pass on old code (must fail)",
        ])

    def test_sandbox_names_are_free(self) -> None:
        (self.work / "sandboxes" / "validate-slow-board-1").mkdir(parents=True)
        report = validate(self.project, self.store.load("slow-board"), self.work)
        self.assertTrue(report.valid)
        self.assertEqual(
            [p.name for p in (self.work / "sandboxes").iterdir()],
            ["validate-slow-board-1"],
        )


if __name__ == "__main__":
    unittest.main()
