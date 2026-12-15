"""Unit tests for specful.project."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest import mock


def _gone_soon(pid: int, wait: float = 3.0) -> bool:
    """True once pid no longer runs (a killed orphan may be a zombie briefly)."""
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        try:
            with open(f"/proc/{pid}/stat") as fh:
                if fh.read().split(") ", 1)[1].startswith("Z"):
                    return True
        except (FileNotFoundError, ProcessLookupError):
            return True
        except OSError:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
        time.sleep(0.05)
    return False

from specful.errors import ProjectError
from specful.project import load_project


def _init_git_repo(path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=path, check=True)
    (path / "README.md").write_text("hi\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=path, check=True)


class ProjectConnectorTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.repo = self.root / "target-repo"
        self.repo.mkdir()
        _init_git_repo(self.repo)
        self.cfg = self.root / "specful.toml"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_cfg(self, content: str) -> Path:
        self.cfg.write_text(textwrap.dedent(content), encoding="utf-8")
        return self.cfg

    def test_load_project_relative_and_defaults(self) -> None:
        self._write_cfg(
            """
            [project]
            name = "demo"
            path = "./target-repo"
            framework = "django"
            test_command = ["python3", "manage.py", "test", "-v", "2"]
            """
        )
        proj = load_project(self.cfg)
        self.assertEqual(proj.name, "demo")
        self.assertEqual(proj.path, self.repo.resolve())
        self.assertEqual(proj.framework, "django")
        self.assertEqual(proj.copy_untracked, [])
        self.assertEqual(proj.env, {})

    def test_load_project_errors(self) -> None:
        with self.assertRaises(ProjectError):
            load_project(self.root / "missing.toml")

        self._write_cfg("not = [valid")
        with self.assertRaises(ProjectError):
            load_project(self.cfg)

        self._write_cfg("[store]\n")
        with self.assertRaises(ProjectError):
            load_project(self.cfg)

        sub = self.repo / "subdir"
        sub.mkdir()
        self._write_cfg(
            f"""
            [project]
            name = "demo"
            path = "{sub}"
            framework = "django"
            test_command = ["python3", "-V"]
            """
        )
        with self.assertRaises(ProjectError):
            load_project(self.cfg)

        self._write_cfg(
            f"""
            [project]
            name = "demo"
            path = "{self.repo}"
            framework = "flask"
            test_command = ["python3", "-V"]
            """
        )
        with self.assertRaises(ProjectError):
            load_project(self.cfg)

        self._write_cfg(
            f"""
            [project]
            name = "demo"
            path = "{self.repo}"
            framework = "django"
            test_command = []
            """
        )
        with self.assertRaises(ProjectError):
            load_project(self.cfg)

        for bad in ("/abs/path", "../escape", "a/../b"):
            self._write_cfg(
                f"""
                [project]
                name = "demo"
                path = "{self.repo}"
                framework = "django"
                test_command = ["python3"]
                copy_untracked = ["{bad}"]
                """
            )
            with self.assertRaises(ProjectError):
                load_project(self.cfg)

    def test_run_tests_validation_and_parsing(self) -> None:
        runner = self.repo / "fake_test.py"
        runner.write_text(
            textwrap.dedent(
                """
                import os
                import sys

                print("ENV_VAL=" + os.environ.get("CUSTOM_KEY", ""))
                print("CWD_NAME=" + os.path.basename(os.getcwd()))
                print("test_01 (app.tests.T.test_01) ... ok")
                print("test_02 (app.tests.T.test_02)")
                print("Docstring first line. ... FAIL")
                print("test_03 (app.tests.T.test_03) ... ERROR", file=sys.stderr)
                print("test_04 (app.tests.T.test_04) ... skipped 'not needed'")
                print("test_05 (app.tests.T.test_05) ... expected failure")
                print("setUpClass (app.tests.Broken) ... ERROR")
                """
            ),
            encoding="utf-8",
        )
        self._write_cfg(
            f"""
            [project]
            name = "demo"
            path = "{self.repo}"
            framework = "django"
            test_command = ["{sys.executable}", "{runner}"]

            [project.env]
            CUSTOM_KEY = "hello"
            """
        )
        proj = load_project(self.cfg)

        with self.assertRaises(ProjectError):
            proj.run_tests([])
        with self.assertRaises(ProjectError):
            proj.run_tests(["only.two"])

        ids = [
            "app.tests.T.test_01",
            "app.tests.T.test_02",
            "app.tests.T.test_03",
            "app.tests.T.test_04",
            "app.tests.T.test_05",
            "app.tests.Broken.test_06",
            "app.tests.T.test_missing",
        ]
        other_cwd = self.root / "other"
        other_cwd.mkdir()
        run = proj.run_tests(ids, cwd=other_cwd)
        self.assertFalse(run.timed_out)
        self.assertEqual(run.exit_code, 0)
        self.assertIn("ENV_VAL=hello", run.output)
        self.assertIn("CWD_NAME=other", run.output)
        self.assertEqual(
            run.results,
            {
                "app.tests.T.test_01": "pass",
                "app.tests.T.test_02": "fail",
                "app.tests.T.test_03": "error",
                "app.tests.T.test_04": "skip",
                "app.tests.T.test_05": "error",
                "app.tests.Broken.test_06": "error",
                "app.tests.T.test_missing": "missing",
            },
        )

    def test_run_tests_timeout_kills_children(self) -> None:
        pid_file = self.root / "child.pid"
        runner = self.repo / "slow_test.py"
        runner.write_text(
            textwrap.dedent(
                f"""
                import subprocess, sys, time
                print("test_01 (app.tests.T.test_01) ... ok", flush=True)
                child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
                open({str(pid_file)!r}, "w").write(str(child.pid))
                time.sleep(30)
                """
            ),
            encoding="utf-8",
        )
        self._write_cfg(
            f"""
            [project]
            name = "demo"
            path = "{self.repo}"
            framework = "django"
            test_command = ["{sys.executable}", "{runner}"]
            """
        )
        proj = load_project(self.cfg)
        run = proj.run_tests(["app.tests.T.test_01", "app.tests.T.test_02"], timeout=0.3)
        self.assertTrue(run.timed_out)
        self.assertIsNone(run.exit_code)
        self.assertEqual(run.results["app.tests.T.test_01"], "pass")
        self.assertEqual(run.results["app.tests.T.test_02"], "error")
        if pid_file.exists():
            child_pid = int(pid_file.read_text().strip())
            self.assertTrue(_gone_soon(child_pid), "child process still running")


if __name__ == "__main__":
    unittest.main()


class InterleavedOutputTests(unittest.TestCase):
    """Prints from tests (stdout) can land inside Django's result lines (stderr)."""

    def test_parser_and_metrics_tolerate_interleaving(self) -> None:
        from specful._utils import parse_metrics
        from specful.project import _parse_django_output

        output = "\n".join([
            "test_01 (app.tests.T.test_01) ... Applying app.0001_initial... OK",
            "ok",
            "test_02 (app.tests.T.test_02) ... SPECFUL_METRIC queries 7",
            "FAIL",
            "test_03 (app.tests.T.test_03)",
            "some stray print",
            "Doc line. ... ok",
            "test_04 (app.tests.T.test_04) ... weird outcome",
            "test_05 (app.tests.T.test_05) ... skipped 'later'",
            "test_06 (app.tests.T.test_06) ... ok",  # the test printed "ok"...
            "FAIL",                                   # ...Django's result comes last
            "test_07 (app.tests.T.test_07) ... ",
            *[f"log line {n}" for n in range(500)],
            "ok",
        ])
        ids = [f"app.tests.T.test_0{n}" for n in range(1, 8)]
        self.assertEqual(
            _parse_django_output(output, ids, timed_out=False),
            dict(zip(ids, ["pass", "fail", "pass", "error", "skip", "fail", "pass"])),
        )
        self.assertEqual(parse_metrics(output), {"queries": 7.0})

    def test_unbuffered_by_default_but_project_env_wins(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            _init_git_repo(repo)
            script = repo / "env.py"
            script.write_text("import os\nprint('UNBUF=' + os.environ.get('PYTHONUNBUFFERED', ''))\n")
            cfg = Path(tmp) / "c.toml"
            for extra, expected in (("", "UNBUF=1"), ('\n[project.env]\nPYTHONUNBUFFERED = "0"\n', "UNBUF=0")):
                cfg.write_text(textwrap.dedent(f"""
                    [project]
                    name = "demo"
                    path = "{repo}"
                    framework = "django"
                    test_command = ["{sys.executable}", "{script}"]
                    """) + extra)
                with mock.patch.dict(os.environ):
                    os.environ.pop("PYTHONUNBUFFERED", None)
                    run = load_project(cfg).run_tests(["a.b.c"])
                self.assertIn(expected, run.output.splitlines())
