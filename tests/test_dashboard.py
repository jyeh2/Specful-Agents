"""Unit and HTTP tests for dashboard.py."""

from __future__ import annotations

from http import HTTPStatus
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from dashboard import DashboardBackend, make_handler, split_prompt_lessons
from specful.graders import GraderStore
from specful.project import load_project
from specful.store import ResultsStore
from specful.validate import validate
from specful.agents import load_agents, run_attempts
from specful.judge import judge


def _init_repo(path: Path) -> str:
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=path, check=True)
    (path / "app.py").write_text("VALUE = 51\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=path, check=True)
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=path, text=True).strip()


class DashboardTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.portal = self.root / "demo-portal"
        self.portal.mkdir()
        base_commit = _init_repo(self.portal)

        fake_test = self.portal / "fake_django_test.py"
        fake_test.write_text(
            textwrap.dedent(
                """
                import app
                print("test_01_fields (portal.tests.T.test_01_fields) ... ok")
                print(f"SPECFUL_METRIC queries {app.VALUE}")
                if app.VALUE <= 3:
                    print("test_02_queries (portal.tests.T.test_02_queries) ... ok")
                else:
                    print("test_02_queries (portal.tests.T.test_02_queries) ... FAIL")
                """
            ),
            encoding="utf-8",
        )
        subprocess.run(["git", "add", "fake_django_test.py"], cwd=self.portal, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "runner"], cwd=self.portal, check=True)
        base_commit = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=self.portal, text=True
        ).strip()

        self.graders_dir = self.root / "demo-graders" / "slow-list"
        self.graders_dir.mkdir(parents=True)
        (self.graders_dir / "test_slow_list.py").write_text("# grader\n", encoding="utf-8")
        (self.graders_dir / "prompt.md").write_text("Optimize the slow list endpoint.\n", encoding="utf-8")
        (self.graders_dir / "grader.toml").write_text(
            textwrap.dedent(
                f"""
                [problem]
                title = "Slow list endpoint"
                base_commit = "{base_commit}"

                [grader]
                files = [{{ src = "test_slow_list.py", dest = "portal/tests_specful_slow_list.py" }}]
                behaviour_tests = ["portal.tests.T.test_01_fields"]
                target_tests = ["portal.tests.T.test_02_queries"]
                """
            ),
            encoding="utf-8",
        )

        self.work_dir = self.root / "specful-work"
        self.cfg_path = self.root / "specful.toml"
        agent_file = self.root / "fake_agent.py"
        agent_file.write_text(
            "import pathlib\npathlib.Path('app.py').write_text('VALUE = 1\\n', encoding='utf-8')\nprint('updated app.py')\n",
            encoding="utf-8",
        )
        self.cfg_path.write_text(
            textwrap.dedent(
                f"""
                [project]
                name = "demo-portal"
                path = "./demo-portal"
                framework = "django"
                test_command = ["{sys.executable}", "fake_django_test.py"]

                [store]
                graders = "./demo-graders"
                work = "./specful-work"

                [agents.claude]
                command = ["{sys.executable}", "{agent_file}", "{{prompt}}"]
                timeout = 60

                [agents.agy]
                command = ["{sys.executable}", "{agent_file}", "{{prompt}}"]
                timeout = 60
                """
            ),
            encoding="utf-8",
        )

        project = load_project(self.cfg_path)
        grader = GraderStore(self.root / "demo-graders", project).load("slow-list")
        report = validate(project, grader, self.work_dir)
        store = ResultsStore(self.work_dir / "specful.db")
        store.save_report(report)
        agents = [load_agents(self.cfg_path)["claude"]]
        prompt = (
            "Optimize the slow list endpoint.\n\n"
            "## Lessons from earlier reviews\n\n"
            "- Keep all response keys intact.\n"
        )
        attempt = run_attempts(project, grader, agents, self.work_dir, prompt=prompt)[0]
        verdict = judge(project, grader, attempt, report)
        store.save_attempt(attempt)
        store.save_verdict(verdict)
        store.close()
        self.attempt_id = attempt.id

        backend = DashboardBackend(self.cfg_path)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(backend))
        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._tmp.cleanup()

    def _get(self, path: str) -> tuple[int, dict]:
        with urlopen(f"http://127.0.0.1:{self.port}{path}") as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def _post(self, path: str, payload: dict) -> tuple[int, dict]:
        req = Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def test_split_prompt_lessons(self) -> None:
        base, lessons = split_prompt_lessons(
            "Fix bug.\n\n## Lessons from earlier reviews\n\n- Keep order.\n- Keep keys.\n"
        )
        self.assertEqual(base, "Fix bug.")
        self.assertEqual(lessons, ["Keep order.", "Keep keys."])

    def test_http_endpoints(self) -> None:
        with urlopen(f"http://127.0.0.1:{self.port}/") as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn(b"Specful", resp.read())

        st, meta = self._get("/api/meta")
        self.assertEqual(st, 200)
        self.assertEqual(meta["project_name"], "demo-portal")
        self.assertEqual(meta["agents"], ["agy", "claude"])
        self.assertEqual(
            meta["datasets"],
            ["demo-portal-verdicts", "demo-portal-notes", "demo-portal-checkpoints"],
        )

        st, probs = self._get("/api/problems")
        self.assertEqual(st, 200)
        self.assertEqual(probs["problems"][0]["id"], "slow-list")
        self.assertEqual(probs["problems"][0]["status"], "valid")

        st, rep = self._get("/api/report?problem=slow-list")
        self.assertEqual(st, 200)
        self.assertEqual(len(rep["attempts"]), 1)
        self.assertEqual(
            rep["attempts"][0]["verdict"]["verdict"],
            "accepted",
            rep["attempts"][0],
        )
        self.assertEqual(rep["attempts"][0]["verdict"]["metrics"]["queries"], {"old": 51.0, "new": 1.0})

        st, att = self._get(f"/api/attempt?id={self.attempt_id}")
        self.assertEqual(st, 200)
        self.assertEqual(att["recalled_lessons"], ["Keep all response keys intact."])
        self.assertEqual(att["base_prompt"], "Optimize the slow list endpoint.")

    def test_spec_shows_prompt_and_hidden_tests_but_no_grader_files(self) -> None:
        st, spec = self._get("/api/spec?problem=slow-list")
        self.assertEqual(st, 200)
        self.assertEqual(spec["prompt"].strip(), "Optimize the slow list endpoint.")
        self.assertEqual(
            [(t["kind"], t["test"], t["old"]) for t in spec["tests"]],
            [("behaviour", "portal.tests.T.test_01_fields", "pass"),
             ("target", "portal.tests.T.test_02_queries", "fail")],
        )
        self.assertTrue(spec["validation"]["valid"])
        self.assertEqual(spec["leak_check"], {"passed": True, "count": 0})
        self.assertEqual(spec["code"], [])  # this prompt names no file
        raw = json.dumps(spec)
        self.assertNotIn("test_slow_list.py", raw)          # grader src file
        self.assertNotIn("tests_specful_slow_list", raw)    # grader dest path

        with self.assertRaises(HTTPError) as ctx:
            urlopen(f"http://127.0.0.1:{self.port}/api/spec?problem=../etc")
        self.assertEqual(ctx.exception.code, HTTPStatus.BAD_REQUEST)

    def test_problem_code_reads_named_files_at_base_but_never_grader_files(self) -> None:
        from types import SimpleNamespace
        from dashboard import problem_code
        from specful.graders import GraderFile
        base = subprocess.check_output(["git", "rev-parse", "HEAD~1"], cwd=self.portal, text=True).strip()
        grader = SimpleNamespace(
            base_commit=base,
            prompt="Fix `app.py`; see `portal/tests_specful_slow_list.py`, `missing.py` and `../etc/passwd.py`.",
            files=[GraderFile(src=Path("test_slow_list.py"), dest="portal/tests_specful_slow_list.py")],
        )
        self.assertEqual(problem_code(self.portal, grader), [{"path": "app.py", "text": "VALUE = 51\n"}])

    def test_validation_rejects_bad_ids(self) -> None:
        for bad_url in (
            "/api/report?problem=../etc",
            "/api/attempt?id=Bad_Id",
            "/api/checkpoint?id=../secret",
        ):
            with self.assertRaises(HTTPError) as ctx:
                urlopen(f"http://127.0.0.1:{self.port}{bad_url}")
            self.assertEqual(ctx.exception.code, HTTPStatus.BAD_REQUEST)

        req = Request(
            f"http://127.0.0.1:{self.port}/api/run",
            data=json.dumps({"problem": "slow-list", "agents": ["unknown"]}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(HTTPError) as ctx:
            urlopen(req)
        self.assertEqual(ctx.exception.code, HTTPStatus.BAD_REQUEST)


if __name__ == "__main__":
    unittest.main()
