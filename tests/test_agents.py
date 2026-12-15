"""Tests for specful.agents (brief 5)."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

from specful.agents import AgentConfig, load_agents, run_attempt, run_attempts
from specful.errors import AgentError, SandboxError
from specful.graders import GraderStore
from specful.project import load_project

from tests._helpers import APP_FAST, agent_script, make_graders, make_repo, snapshot, write_config


FAST_AGENT = f'''
import os, sys
print("agent sees prompt:", sys.argv[1])
print("cwd:", os.getcwd())
print("leaked env:", [k for k in os.environ if k.startswith("SPECFUL_")])
print("grader present:", os.path.exists("myapp/tests_hidden.py"))
print("oops", file=sys.stderr)
open("myapp/board.py", "w").write({APP_FAST!r})
'''


class LoadAgentsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.cfg = Path(self._tmp.name) / "c.toml"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _load(self, text: str):
        self.cfg.write_text(textwrap.dedent(text))
        return load_agents(self.cfg)

    def test_load(self) -> None:
        self.assertEqual(self._load("[project]\nname='x'\n"), {})
        agents = self._load("""
            [agents.opencode]
            command = ["opencode", "run", "{prompt}"]
            timeout = 60
            [agents.other]
            command = ["x", "--file={prompt_file}"]
        """)
        self.assertEqual(agents["opencode"], AgentConfig("opencode", ["opencode", "run", "{prompt}"], 60.0))
        self.assertEqual(agents["other"].timeout, 1800)

    def test_errors(self) -> None:
        for bad in (
            '[agents.a]\ncommand = []\n',
            '[agents.a]\ncommand = "x {prompt}"\n',
            '[agents.a]\ncommand = ["x", 1, "{prompt}"]\n',
            '[agents.a]\ncommand = ["x", "prompt"]\n',
            '[agents.a]\ncommand = ["x", "{prompt}"]\ntimeout = 0\n',
            '[agents.a]\ncommand = ["x", "{prompt}"]\ntimeout = "5"\n',
            '[agents.Bad]\ncommand = ["x", "{prompt}"]\n',
            '[agents.a]\ntimeout = 5\n',
        ):
            with self.subTest(bad=bad), self.assertRaises(AgentError):
                self._load(bad)


class RunAttemptTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.repo, self.commit = make_repo(self.root)
        graders = make_graders(self.root, self.commit)
        self.project = load_project(write_config(self.root, self.repo, graders))
        self.grader = GraderStore(graders, self.project).load("slow-board")
        self.work = self.root / "work"
        self.before = snapshot(self.repo)

    def tearDown(self) -> None:
        self.assertEqual(snapshot(self.repo), self.before)
        self._tmp.cleanup()

    def _agent(self, name: str, body: str, timeout: float = 30) -> AgentConfig:
        script = agent_script(self.root, name, body)
        return AgentConfig(name, [sys.executable, str(script), "{prompt}"], timeout)

    def test_finished_attempt(self) -> None:
        agent = self._agent("fast", FAST_AGENT)
        with mock.patch.dict(os.environ, {"SPECFUL_SECRET": "x"}):
            attempt = run_attempt(self.project, self.grader, agent, self.work, "a-1",
                                  prompt="custom {prompt_file} prompt")
        self.assertEqual((attempt.status, attempt.exit_code), ("finished", 0))
        self.assertEqual(attempt.changed_paths, ["myapp/board.py"])
        self.assertIn("SPECFUL_METRIC queries\", 1", attempt.diff)
        log = attempt.transcript_path.read_text()
        self.assertIn("agent sees prompt: custom {prompt_file} prompt", log)
        self.assertIn(f"cwd: {self.work / 'sandboxes' / 'a-1'}", log)
        self.assertIn("leaked env: []", log)
        self.assertIn("grader present: False", log)
        self.assertIn("oops", log)
        self.assertEqual((self.work / "prompts" / "a-1.md").read_text(),
                         "custom {prompt_file} prompt")
        self.assertTrue(attempt.started_at.endswith("Z"))
        self.assertTrue(attempt.sandbox_path.is_dir())  # kept for the judge

    def test_denylisted_env_never_reaches_agent(self) -> None:
        from specful._utils import AGENT_ENV_DENYLIST
        agent = self._agent("envdump", "import os; print(sorted(k for k in os.environ if k.endswith('_SECRETISH') or k in ('SNYK_TOKEN', 'LLM_API_KEY')))")
        with mock.patch.dict(os.environ, {"SNYK_TOKEN": "x", "LLM_API_KEY": "same-as-dotenv", "LOADED_SECRETISH": "y", "OTHER_SECRETISH": "z"}), \
                mock.patch("specful.agents.AGENT_ENV_DENYLIST", AGENT_ENV_DENYLIST | {"LOADED_SECRETISH"}):
            attempt = run_attempt(self.project, self.grader, agent, self.work, "env-1")
        self.assertIn("['OTHER_SECRETISH']", attempt.transcript_path.read_text())

    def test_prompt_file_and_default_prompt(self) -> None:
        agent = self._agent("reader", "import sys; print(open(sys.argv[1]).read())")
        agent.command = [sys.executable, agent.command[1], "{prompt_file}"]
        attempt = run_attempt(self.project, self.grader, agent, self.work, "a-2")
        self.assertIn(self.grader.prompt, attempt.transcript_path.read_text())
        self.assertEqual(attempt.changed_paths, [])

    def test_failed_timeout_and_unstartable(self) -> None:
        failed = run_attempt(self.project, self.grader,
                             self._agent("bad", "raise SystemExit(3)"), self.work, "f-1")
        self.assertEqual((failed.status, failed.exit_code), ("failed", 3))
        slow = run_attempt(self.project, self.grader,
                           self._agent("slow", "import time; time.sleep(30)", timeout=0.5),
                           self.work, "t-1")
        self.assertEqual((slow.status, slow.exit_code), ("timeout", None))
        self.assertLess(slow.duration_seconds, 10)
        gone = AgentConfig("gone", [str(self.root / "no-such-agent"), "{prompt}"])
        missing = run_attempt(self.project, self.grader, gone, self.work, "m-1")
        self.assertEqual((missing.status, missing.exit_code), ("failed", None))
        self.assertIn("could not start", missing.transcript_path.read_text())

    def test_sandbox_errors_propagate(self) -> None:
        agent = self._agent("fast", FAST_AGENT)
        with self.assertRaises(SandboxError):
            run_attempt(self.project, self.grader, agent, self.work, "Bad Id")

    def test_run_attempts_parallel_ids_and_order(self) -> None:
        (self.work / "sandboxes" / "slow-board-fast-1").mkdir(parents=True)
        agents = [
            self._agent("fast", FAST_AGENT),
            self._agent("crash", "raise RuntimeError('boom')"),
            self._agent("fast", FAST_AGENT),
        ]
        attempts = run_attempts(self.project, self.grader, agents, self.work)
        self.assertEqual([a.id for a in attempts],
                         ["slow-board-fast-2", "slow-board-crash-1", "slow-board-fast-3"])
        self.assertEqual([a.status for a in attempts], ["finished", "failed", "finished"])


if __name__ == "__main__":
    unittest.main()
