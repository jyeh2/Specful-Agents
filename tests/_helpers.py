"""Shared fixtures: a tiny git project whose tests run with `unittest -v`.

Python's `unittest -v` prints the same `name (id) ... ok` lines as Django's
`manage.py test -v 2`, so it stands in for Django here.
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import textwrap


APP_SLOW = '''\
def leaderboard(members):
    """Return names ordered by points, highest first; ties keep input order."""
    print("SPECFUL_METRIC queries", len(members) + 1)
    return [m["name"] for m in sorted(members, key=lambda m: -m["points"])]
'''

APP_FAST = '''\
def leaderboard(members):
    """Return names ordered by points, highest first; ties keep input order."""
    print("SPECFUL_METRIC queries", 1)
    return [m["name"] for m in sorted(members, key=lambda m: -m["points"])]
'''

APP_FAST_BROKEN = '''\
def leaderboard(members):
    print("SPECFUL_METRIC queries", 1)
    return [m["name"] for m in sorted(members, key=lambda m: (-m["points"], m["name"]))]
'''

GRADER_TEST = '''\
import unittest
from contextlib import redirect_stdout
import io

from myapp.board import leaderboard

MEMBERS = [{"name": "zed", "points": 3}, {"name": "amy", "points": 3},
           {"name": "bob", "points": 5}]


def run():
    buf = io.StringIO()
    with redirect_stdout(buf):
        names = leaderboard(MEMBERS)
    print(buf.getvalue(), end="")
    queries = int(buf.getvalue().split()[-1])
    return names, queries


class BoardTests(unittest.TestCase):
    def test_01_order(self):
        names, _ = run()
        self.assertEqual(names[0], "bob")

    def test_02_ties(self):
        """Equal points keep input order."""
        names, _ = run()
        self.assertEqual(names, ["bob", "zed", "amy"])

    def test_10_query_count(self):
        _, queries = run()
        self.assertLessEqual(queries, 1)
'''

PROMPT = "The leaderboard makes one query per member. Make it fast.\n"

BEHAVIOUR = [
    "myapp.tests_hidden.BoardTests.test_01_order",
    "myapp.tests_hidden.BoardTests.test_02_ties",
]
TARGET = ["myapp.tests_hidden.BoardTests.test_10_query_count"]


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout


def make_repo(root: Path) -> tuple[Path, str]:
    """Create root/demo, a git repo with the slow app. Returns (path, commit)."""
    repo = root / "demo"
    (repo / "myapp").mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "test@example.com")
    git(repo, "config", "user.name", "Test")
    (repo / "myapp" / "__init__.py").write_text("")
    (repo / "myapp" / "board.py").write_text(APP_SLOW)
    (repo / ".gitignore").write_text("__pycache__/\n*.pyc\nlocal/\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    return repo, git(repo, "rev-parse", "HEAD").strip()


def make_graders(root: Path, commit: str, problem_id: str = "slow-board",
                 extra_toml: str = "") -> Path:
    graders = root / "graders"
    folder = graders / problem_id
    folder.mkdir(parents=True)
    (folder / "test_board.py").write_text(GRADER_TEST)
    (folder / "prompt.md").write_text(PROMPT)
    (folder / "grader.toml").write_text(textwrap.dedent(f'''\
        [problem]
        title = "Leaderboard is slow"
        base_commit = "{commit}"

        [grader]
        files = [{{ src = "test_board.py", dest = "myapp/tests_hidden.py" }}]
        behaviour_tests = {BEHAVIOUR!r}
        target_tests = {TARGET!r}
        ''').replace("'", '"') + extra_toml)
    return graders


def write_config(root: Path, repo: Path, graders: Path, agents: str = "") -> Path:
    cfg = root / "specful.toml"
    cfg.write_text(textwrap.dedent(f'''\
        [project]
        name = "demo"
        path = "{repo}"
        framework = "django"
        test_command = ["{sys.executable}", "-B", "-m", "unittest", "-v"]

        [store]
        graders = "{graders}"
        work = "{root / 'work'}"
        ''') + agents)
    return cfg


def agent_script(root: Path, name: str, body: str) -> Path:
    """Write a fake agent: a Python script run in the sandbox."""
    path = root / f"{name}.py"
    path.write_text(textwrap.dedent(body))
    return path


def snapshot(repo: Path) -> tuple[str, str, str]:
    return (
        git(repo, "rev-parse", "HEAD"),
        git(repo, "branch", "--show-current"),
        git(repo, "status", "--porcelain"),
    )
