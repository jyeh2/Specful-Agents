"""Tests for specful.sandbox (brief 3)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from specful.errors import SandboxError
from specful.project import load_project
from specful.sandbox import create_sandbox

from tests._helpers import git, make_graders, make_repo, snapshot, write_config


class SandboxTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.repo, self.commit = make_repo(self.root)
        (self.repo / "local").mkdir()
        (self.repo / "local" / "settings.txt").write_text("secret-ish local config\n")
        (self.repo / "migr").mkdir()  # untracked, not ignored
        (self.repo / "migr" / "0001.py").write_text("# migration\n")
        graders = make_graders(self.root, self.commit)
        project = load_project(write_config(self.root, self.repo, graders))
        self.project = replace(project, copy_untracked=["local", "migr"])
        self.work = self.root / "work"
        self.before = snapshot(self.repo)

    def tearDown(self) -> None:
        self.assertEqual(snapshot(self.repo), self.before)
        self._tmp.cleanup()

    def test_create_read_destroy(self) -> None:
        sb = create_sandbox(self.project, self.commit[:8], self.work, "a-1")
        self.assertEqual(sb.path, self.work / "sandboxes" / "a-1")
        self.assertEqual(sb.base_commit, self.commit)
        self.assertEqual(git(sb.path, "branch", "--show-current").strip(), "")
        self.assertTrue((sb.path / "local" / "settings.txt").is_file())
        self.assertEqual(sb.changed_paths(), [])
        self.assertEqual(sb.diff(), "")

        (sb.path / "myapp" / "board.py").write_text("changed\n")
        (sb.path / "myapp" / "new.py").write_text("new\n")
        (sb.path / "myapp" / "__init__.py").unlink()
        (sb.path / "myapp" / "cache.pyc").write_text("ignored")
        (sb.path / "local" / "extra.txt").write_text("under copy_untracked")
        (sb.path / "migr" / "0002.py").write_text("# agent migration\n")
        index_before = git(sb.path, "status", "--porcelain")
        self.assertEqual(
            sb.changed_paths(),
            ["myapp/__init__.py", "myapp/board.py", "myapp/new.py"],
        )
        diff = sb.diff()
        self.assertIn("diff --git a/myapp/new.py b/myapp/new.py", diff)
        self.assertIn("new file mode", diff)
        self.assertIn("deleted file mode", diff)
        self.assertIn("+changed", diff)
        self.assertNotIn("cache.pyc", diff)
        self.assertNotIn("local/", diff)
        self.assertNotIn("migr", diff)
        self.assertEqual(git(sb.path, "status", "--porcelain"), index_before)

        sb.destroy()
        self.assertFalse(sb.path.exists())
        self.assertNotIn(str(sb.path), git(self.repo, "worktree", "list"))
        sb.destroy()  # second time is a no-op

    def test_create_errors(self) -> None:
        bad = [
            dict(name="Bad_Name"),
            dict(base_commit="deadbeefdeadbeef"),
            dict(base_commit="--help"),
            dict(work_dir=self.repo / "work"),
            dict(work_dir=self.repo),
        ]
        for override in bad:
            with self.subTest(**{k: str(v) for k, v in override.items()}):
                args = dict(project=self.project, base_commit=self.commit,
                            work_dir=self.work, name="x")
                args.update(override)
                with self.assertRaises(SandboxError):
                    create_sandbox(**args)
        sb = create_sandbox(self.project, self.commit, self.work, "dup")
        with self.assertRaises(SandboxError):
            create_sandbox(self.project, self.commit, self.work, "dup")
        sb.destroy()

    def test_failed_copy_cleans_up(self) -> None:
        project = replace(self.project, copy_untracked=["local", "missing-dir"])
        with self.assertRaises(SandboxError):
            create_sandbox(project, self.commit, self.work, "broken")
        self.assertFalse((self.work / "sandboxes" / "broken").exists())
        self.assertEqual(git(self.repo, "worktree", "list").count("\n"), 1)


if __name__ == "__main__":
    unittest.main()
