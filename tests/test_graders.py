"""Tests for specful.graders (brief 2)."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from specful.errors import GraderError
from specful.graders import GraderStore
from specful.project import load_project

from tests._helpers import BEHAVIOUR, PROMPT, TARGET, make_graders, make_repo, write_config


class GraderStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.repo, self.commit = make_repo(self.root)
        self.graders = make_graders(self.root, self.commit)
        self.project = load_project(write_config(self.root, self.repo, self.graders))
        self.store = GraderStore(self.graders, self.project)
        self.folder = self.graders / "slow-board"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_store_rejects_missing_or_overlapping_root(self) -> None:
        with self.assertRaises(GraderError):
            GraderStore(self.root / "nope", self.project)
        with self.assertRaises(GraderError):
            GraderStore(self.repo, self.project)
        inside = self.repo / "graders"
        inside.mkdir()
        with self.assertRaises(GraderError):
            GraderStore(inside, self.project)
        with self.assertRaises(GraderError):
            GraderStore(self.root, self.project)  # project inside the store

    def test_problem_ids_sorted_and_filtered(self) -> None:
        (self.graders / "Bad_Name").mkdir()
        (self.graders / "Bad_Name" / "grader.toml").write_text("")
        (self.graders / "no-toml").mkdir()
        make_graders(self.root, self.commit, "a-first")
        self.assertEqual(self.store.problem_ids(), ["a-first", "slow-board"])

    def test_load(self) -> None:
        grader = self.store.load("slow-board")
        self.assertEqual(grader.title, "Leaderboard is slow")
        self.assertEqual(grader.base_commit, self.commit)
        self.assertEqual(grader.behaviour_tests, BEHAVIOUR)
        self.assertEqual(grader.target_tests, TARGET)
        self.assertEqual(grader.prompt, PROMPT)
        self.assertEqual(grader.files[0].src, self.folder / "test_board.py")
        self.assertEqual(grader.files[0].dest, "myapp/tests_hidden.py")

    def test_load_bad_ids(self) -> None:
        for pid in ("../x", "Slow", "missing"):
            with self.assertRaises(GraderError):
                self.store.load(pid)

    def _rewrite(self, old: str, new: str) -> None:
        toml = self.folder / "grader.toml"
        text = toml.read_text()
        self.assertIn(old, text)
        toml.write_text(text.replace(old, new))

    def test_load_errors(self) -> None:
        cases = [
            ('title = "Leaderboard is slow"\n', ""),
            ('"myapp.tests_hidden.BoardTests.test_10_query_count"', ""),
            ('test_02_ties"]', 'test_02_ties", "myapp.tests_hidden.BoardTests.test_10_query_count"]'),
            ('test_02_ties"]', 'test_02_ties", "myapp.tests_hidden.BoardTests.test_02_ties"]'),
            ('src = "test_board.py"', 'src = "nope.py"'),
            ('src = "test_board.py"', 'src = "../../demo/myapp/board.py"'),
            ('dest = "myapp/tests_hidden.py"', 'dest = "/abs.py"'),
            ('dest = "myapp/tests_hidden.py"', 'dest = "a/../b.py"'),
            ('{ src = "test_board.py", dest = "myapp/tests_hidden.py" }',
             '{ src = "test_board.py", dest = "x.py" }, { src = "prompt.md", dest = "x.py" }'),
            ("[grader]", "[grader\n"),
        ]
        original = (self.folder / "grader.toml").read_text()
        for old, new in cases:
            with self.subTest(new=new):
                (self.folder / "grader.toml").write_text(original)
                self._rewrite(old, new)
                with self.assertRaises(GraderError):
                    self.store.load("slow-board")

    def test_missing_prompt(self) -> None:
        (self.folder / "prompt.md").unlink()
        with self.assertRaises(GraderError):
            self.store.load("slow-board")

    def test_leak_check(self) -> None:
        for leak in ("test_02_ties", "myapp/tests_hidden.py", "test_board.py"):
            with self.subTest(leak=leak):
                (self.folder / "prompt.md").write_text(f"Hint: see {leak}\n")
                with self.assertRaises(GraderError) as ctx:
                    self.store.load("slow-board")
                self.assertIn(leak, str(ctx.exception))
        (self.folder / "prompt.md").write_text("TEST_02_TIES differs in case\n")
        self.store.load("slow-board")

    def test_install_and_uninstall(self) -> None:
        grader = self.store.load("slow-board")
        checkout = self.root / "checkout"
        checkout.mkdir()
        (self.folder / "grader.toml").write_text(
            (self.folder / "grader.toml").read_text().replace(
                'dest = "myapp/tests_hidden.py"', 'dest = "deep/er/tests_hidden.py"'
            )
        )
        grader = self.store.load("slow-board")
        paths = grader.install(checkout)
        self.assertEqual(paths, [checkout / "deep/er/tests_hidden.py"])
        self.assertEqual(paths[0].read_text(), (self.folder / "test_board.py").read_text())
        grader.uninstall(checkout)
        self.assertEqual(list(checkout.iterdir()), [])
        grader.uninstall(checkout)  # already gone is fine

    def test_install_refuses_existing_dest(self) -> None:
        grader = self.store.load("slow-board")
        checkout = self.root / "checkout"
        (checkout / "myapp").mkdir(parents=True)
        (checkout / "myapp" / "tests_hidden.py").write_text("agent wrote this")
        with self.assertRaises(GraderError):
            grader.install(checkout)
        self.assertEqual((checkout / "myapp" / "tests_hidden.py").read_text(), "agent wrote this")


if __name__ == "__main__":
    unittest.main()
