"""Tests for specful.config, specful.store and specful.cli (brief 7)."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

from specful.cli import main
from specful.config import load_paths
from specful.errors import StoreError
from specful.store import ResultsStore

from tests._helpers import (
    APP_FAST, APP_FAST_BROKEN, BEHAVIOUR, TARGET, agent_script, make_graders, make_repo,
    snapshot, write_config,
)
from tests.test_judge import writer


class FakeMemory:
    """In-process Memory: substring recall, so tests stay offline."""

    def __init__(self) -> None:
        self.data: dict[str, list[str]] = {}
        self.calls: list[tuple] = []

    def remember(self, text: str, dataset: str) -> None:
        self.calls.append(("remember", dataset))
        self.data.setdefault(dataset, []).append(text)

    def recall(self, query: str, datasets: list[str]) -> list[str]:
        self.calls.append(("recall", query, tuple(datasets)))
        return [t for d in datasets for t in self.data.get(d, [])]

    def improve(self, text: str, dataset: str) -> None:
        self.calls.append(("improve", dataset))
        self.data.setdefault(dataset, []).append(text)

    def forget(self, dataset: str) -> None:
        self.calls.append(("forget", dataset))
        self.data.pop(dataset, None)

    def visualize(self, dataset: str, path: Path) -> bool:
        self.calls.append(("visualize", dataset))
        if not self.data.get(dataset):
            return False
        path.write_text("<html>graph</html>")
        return True


def run_cli(argv: list[str], memory=None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv, memory=memory)
    return code, out.getvalue(), err.getvalue()


class ConfigAndStoreTests(unittest.TestCase):
    def test_load_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "c.toml"
            cfg.write_text('[store]\ngraders = "g"\nwork = "/tmp/../' + tmp.lstrip("/") + '/w"\n')
            graders, work = load_paths(cfg)
            self.assertEqual(graders, (Path(tmp) / "g").resolve())
            self.assertEqual(work, (Path(tmp) / "w").resolve())
            self.assertTrue(work.is_dir())
            cfg.write_text('[store]\ngraders = "g"\n')
            with self.assertRaises(StoreError):
                load_paths(cfg)

    def test_readonly_store_never_creates_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "specful.db"
            store = ResultsStore(db, readonly=True)
            self.assertIsNone(store.get_report("x"))
            self.assertEqual(store.list_attempts("x"), [])
            self.assertFalse(db.exists())
            store.close()


class CliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name).resolve()
        cls.repo, commit = make_repo(cls.root)
        cls.graders = make_graders(cls.root, commit, extra_toml=textwrap.dedent(f'''
            [hints]
            "{BEHAVIOUR[1]}" = "Members with equal points must keep their original order."
            '''))
        fast = agent_script(cls.root, "fast", writer(APP_FAST))
        broken = agent_script(cls.root, "broken", writer(APP_FAST_BROKEN))
        evil = agent_script(cls.root, "evil", "print('\\x1b[31mred')\n")
        agents = textwrap.dedent(f'''
            [agents.fast]
            command = ["{sys.executable}", "{fast}", "{{prompt}}"]
            [agents.broken]
            command = ["{sys.executable}", "{broken}", "{{prompt}}"]
            [agents.evil]
            command = ["{sys.executable}", "{evil}", "{{prompt_file}}"]
            ''')
        cls.cfg = str(write_config(cls.root, cls.repo, cls.graders, agents))
        cls.before = snapshot(cls.repo)

    @classmethod
    def tearDownClass(cls) -> None:
        assert snapshot(cls.repo) == cls.before
        cls._tmp.cleanup()

    def cli(self, *argv: str, memory=None) -> tuple[int, str, str]:
        return run_cli(["--config", self.cfg, *argv], memory or FakeMemory())

    def _db_hash(self) -> str:
        return hashlib.sha256((self.root / "work" / "specful.db").read_bytes()).hexdigest()


    def test_graph_draws_dataset_or_says_empty(self) -> None:
        mem = FakeMemory()
        code, out, _ = self.cli("graph", memory=mem)
        self.assertEqual((code, out.strip()), (1, "demo-verdicts is empty: nothing to draw"))
        mem.data["demo-verdicts"] = ["lesson"]
        target = self.root / "g.html"
        code, out, _ = self.cli("graph", "verdicts", "--out", str(target), memory=mem)
        self.assertEqual(code, 0)
        self.assertEqual(target.read_text(), "<html>graph</html>")
        code, _, err = self.cli("graph", "bogus", memory=mem)
        self.assertEqual(code, 2)
    def test_end_to_end(self) -> None:
        code, out, _ = self.cli("problems")
        self.assertEqual((code, out), (0, "slow-board  not-validated  Leaderboard is slow\n"))

        code, out, err = self.cli("run", "slow-board", "--agents", "fast")
        self.assertEqual((code, out, err), (2, "", "error: validate first\n"))

        code, out, _ = self.cli("validate", "slow-board")
        self.assertEqual((code, out), (0, "valid\n"))
        code, out, _ = run_cli(["problems", "--json", "--config", self.cfg])
        self.assertEqual(json.loads(out), [
            {"id": "slow-board", "title": "Leaderboard is slow", "status": "valid"}])

        code, out, _ = self.cli("run", "slow-board", "--agents", "broken,fast,evil")
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual(lines[-3:], [
            "slow-board-broken-1 finished rejected",
            "slow-board-fast-1 finished accepted",
            "slow-board-evil-1 finished no-fix",
        ])

        db_before = self._db_hash()
        code, out, _ = self.cli("report", "slow-board")
        self.assertEqual(code, 0)
        report_lines = out.splitlines()
        self.assertEqual(report_lines[:3], ["slow-board: Leaderboard is slow", "grader: valid", ""])
        header = report_lines[3]
        self.assertRegex(header, r"^ATTEMPT\s{2,}AGENT\s{2,}STATUS\s{2,}VERDICT\s{2,}BEHAVIOUR\s{2,}TARGET$")
        rows = {line.split()[0]: line.split() for line in report_lines[4:]}
        self.assertEqual(rows["slow-board-broken-1"][3:], ["rejected", "1/2", "1/1"])
        self.assertEqual(rows["slow-board-fast-1"][3:], ["accepted", "2/2", "1/1"])
        self.assertEqual(rows["slow-board-evil-1"][3:], ["no-fix", "-", "-"])
        col = header.index("VERDICT")
        self.assertTrue(all(line[col - 2:col] == "  " for line in report_lines[4:]))

        code, out, _ = self.cli("report", "slow-board", "--json")
        doc = json.loads(out)
        self.assertTrue(doc["problem"]["validation"]["valid"])
        self.assertEqual(len(doc["attempts"]), 3)

        code, out, _ = self.cli("show", "slow-board-broken-1")
        self.assertEqual(code, 0)
        shown = out.splitlines()
        self.assertEqual(shown[0:3], ["attempt: slow-board-broken-1", "agent: broken", "status: finished"])
        self.assertRegex(shown[3], r"^duration: \d+\.\ds$")
        self.assertEqual(shown[4:], [
            "verdict: rejected",
            f"  - changed behaviour: {BEHAVIOUR[1]} is fail",
            "tests:",
            f"  pass -> pass  behaviour  {BEHAVIOUR[0]}",
            f"  pass -> fail  behaviour  {BEHAVIOUR[1]}",
            f"  fail -> pass  target  {TARGET[0]}",
            "metrics:",
            "  queries: 4 -> 1",
        ])

        code, out, _ = self.cli("show", "slow-board-fast-1", "--diff")
        self.assertTrue(out.startswith("diff --git a/myapp/board.py"))
        code, out, _ = self.cli("show", "slow-board-evil-1", "--transcript")
        self.assertEqual(out, "\x1b[31mred\n")
        code, out, _ = self.cli("show", "slow-board-evil-1")
        self.assertNotIn("\x1b", out)
        code, out, _ = self.cli("show", "slow-board-fast-1", "--json")
        self.assertEqual(json.loads(out)["verdict"]["verdict"], "accepted")
        self.assertEqual(self._db_hash(), db_before)

    def test_errors_exit_2(self) -> None:
        for argv in (
            ["show", "nope-1"],
            ["show", "../x"],
            ["report", "unknown"],
            ["validate", "Bad"],
            ["run", "slow-board", "--agents", "ghost"],
            ["frobnicate"],
        ):
            with self.subTest(argv=argv):
                code, out, err = self.cli(*argv)
                self.assertEqual(code, 2)
                self.assertTrue(err.startswith("error: "), err)
                self.assertEqual(err.count("\n"), 1)
        code, _, err = run_cli(["problems", "--config", str(self.root / "missing.toml")])
        self.assertEqual(code, 2)

    def test_python_dash_m(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "specful", "problems", "--config", self.cfg],
            capture_output=True, text=True, cwd=Path(__file__).resolve().parents[1],
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("slow-board", proc.stdout)


if __name__ == "__main__":
    unittest.main()
