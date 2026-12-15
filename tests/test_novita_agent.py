"""Unit and mocked HTTP integration tests for specful.novita_agent."""

from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest

from specful.agents import load_agents, run_attempts
from specful.errors import AgentError
from specful.graders import GraderStore
from specful.novita_agent import (
    apply_edits,
    load_api_key,
    parse_agent_response,
    run_novita_agent,
    validate_base_url,
)
from specful.project import load_project


def _init_repo(path: Path) -> str:
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=path, check=True)
    (path / "views.py").write_text("QUERIES = 51\n", encoding="utf-8")
    subprocess.run(["git", "add", "views.py"], cwd=path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=path, check=True)
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=path, text=True).strip()


class _FakeNovitaState:
    def __init__(self) -> None:
        self.last_auth: str = ""
        self.last_model: str = ""
        self.last_prompt: str = ""


def _start_mock_novita(state: _FakeNovitaState) -> tuple[ThreadingHTTPServer, threading.Thread]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            return

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/v1/chat/completions":
                self.send_response(HTTPStatus.NOT_FOUND)
                self.end_headers()
                return
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            state.last_auth = self.headers.get("Authorization", "")
            state.last_model = body.get("model", "")
            state.last_prompt = body["messages"][-1]["content"]

            reply = {
                "summary": "Switched endpoint to select_related",
                "edits": [{"path": "views.py", "content": "QUERIES = 1\n"}],
            }
            payload = json.dumps(
                {"choices": [{"message": {"content": json.dumps(reply)}}]}
            ).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


class NovitaAgentTests(unittest.TestCase):
    def test_validate_base_url(self) -> None:
        self.assertEqual(
            validate_base_url("https://api.novita.ai/openai/"),
            "https://api.novita.ai/openai",
        )
        self.assertEqual(
            validate_base_url("http://127.0.0.1:8080"),
            "http://127.0.0.1:8080",
        )
        with self.assertRaises(AgentError):
            validate_base_url("http://api.novita.ai/openai")

    def test_load_api_key_from_env_and_dotenv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text('NOVITA_API_KEY="nv-test-123"\n', encoding="utf-8")
            old = os.environ.pop("NOVITA_API_KEY", None)
            try:
                self.assertEqual(load_api_key(env_file=env_file), "nv-test-123")
                os.environ["NOVITA_API_KEY"] = "nv-env-456"
                self.assertEqual(load_api_key(env_file=env_file), "nv-env-456")
            finally:
                os.environ.pop("NOVITA_API_KEY", None)
                if old is not None:
                    os.environ["NOVITA_API_KEY"] = old

    def test_parse_and_apply_edits_security(self) -> None:
        summary, edits = parse_agent_response(
            '```json\n{"summary": "ok", "edits": [{"path": "a/b.py", "content": "x = 1\\n"}]}\n```'
        )
        self.assertEqual(summary, "ok")
        self.assertEqual(len(edits), 1)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            written = apply_edits(root, edits)
            self.assertEqual(written, ["a/b.py"])
            self.assertEqual((root / "a/b.py").read_text(encoding="utf-8"), "x = 1\n")

            for bad_path in ("../escape.py", "/etc/passwd", ".git/config"):
                with self.assertRaises(AgentError):
                    apply_edits(root, [{"path": bad_path, "content": "bad"}])

    def test_run_novita_agent_and_specful_integration(self) -> None:
        state = _FakeNovitaState()
        server, thread = _start_mock_novita(state)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                portal = root / "demo-portal"
                portal.mkdir()
                base_commit = _init_repo(portal)

                graders = root / "demo-graders" / "slow-list"
                graders.mkdir(parents=True)
                (graders / "test_slow.py").write_text("# test\n", encoding="utf-8")
                (graders / "prompt.md").write_text("Optimize views.py\n", encoding="utf-8")
                (graders / "grader.toml").write_text(
                    textwrap.dedent(
                        f"""
                        [problem]
                        title = "Slow list"
                        base_commit = "{base_commit}"

                        [grader]
                        files = [{{ src = "test_slow.py", dest = "tests_slow.py" }}]
                        behaviour_tests = ["app.tests.T.test_01"]
                        target_tests = ["app.tests.T.test_02"]
                        """
                    ),
                    encoding="utf-8",
                )

                novita_script = Path(__file__).resolve().parent.parent / "specful" / "novita_agent.py"
                work_dir = root / "specful-work"
                cfg = root / "specful.toml"
                cfg.write_text(
                    textwrap.dedent(
                        f"""
                        [project]
                        name = "demo-portal"
                        path = "./demo-portal"
                        framework = "django"
                        test_command = ["{sys.executable}", "-V"]

                        [project.env]
                        NOVITA_API_KEY = "nv-secret-key"
                        NOVITA_BASE_URL = "http://127.0.0.1:{server.server_port}"
                        NOVITA_MODEL = "deepseek/deepseek-v4.1-flash"
                        PYTHONPATH = "{Path(__file__).resolve().parent.parent}"

                        [store]
                        graders = "./demo-graders"
                        work = "./specful-work"

                        [agents.novita]
                        command = ["{sys.executable}", "{novita_script}", "--prompt-file", "{{prompt_file}}"]
                        timeout = 60
                        """
                    ),
                    encoding="utf-8",
                )

                project = load_project(cfg)
                grader = GraderStore(root / "demo-graders", project).load("slow-list")
                agents = [load_agents(cfg)["novita"]]
                attempts = run_attempts(
                    project,
                    grader,
                    agents,
                    work_dir,
                    prompt="Optimize views.py\n\n## Lessons from earlier reviews\n\n- Keep keys.\n",
                )
                self.assertEqual(len(attempts), 1)
                att = attempts[0]
                self.assertEqual(att.status, "finished")
                self.assertEqual(att.changed_paths, ["views.py"])
                self.assertIn("QUERIES = 1", att.diff)
                self.assertEqual(state.last_auth, "Bearer nv-secret-key")
                self.assertEqual(state.last_model, "deepseek/deepseek-v4.1-flash")
                self.assertIn("Keep keys.", state.last_prompt)
                transcript = att.transcript_path.read_text(encoding="utf-8")
                self.assertNotIn("nv-secret-key", transcript)
                self.assertIn("edited files: views.py", transcript)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
