"""Novita agent on real-size repositories: chosen context, replacement edits,
streamed answers and retries; and a project's own memory folder."""

from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest

from specful.config import load_memory_root
from specful.errors import AgentError, StoreError
from specful.novita_agent import (
    apply_edits,
    call_novita,
    collect_repo_context,
    parse_agent_response,
)


def _repo(root: Path, files: dict[str, str]) -> None:
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=root, check=True)


class ContextTests(unittest.TestCase):
    def test_include_limits_files_and_folders(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _repo(root, {
                "AGENTS.md": "rules\n",
                "app/views.py": "v\n",
                "app/sub/models.py": "m\n",
                "frontend/app.js": "js\n",
                "README.md": "readme\n",
            })
            got = [rel for rel, _ in collect_repo_context(root, include=["app/", "AGENTS.md"])]
            self.assertEqual(sorted(got), ["AGENTS.md", "app/sub/models.py", "app/views.py"])

    def test_file_cap_is_configurable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _repo(root, {"big.py": "x" * 30_000, "small.py": "y\n"})
            stock = [rel for rel, _ in collect_repo_context(root)]
            self.assertEqual(stock, ["small.py"])  # 24 KiB default skips big.py
            wide = [rel for rel, _ in collect_repo_context(root, max_file_bytes=64 * 1024)]
            self.assertEqual(sorted(wide), ["big.py", "small.py"])


class ReplacementEditTests(unittest.TestCase):
    def test_parse_accepts_whole_files_and_replacements(self) -> None:
        _, edits = parse_agent_response(json.dumps({"summary": "s", "edits": [
            {"path": "a.py", "content": "A"},
            {"path": "b.py", "old": "x", "new": "y"},
        ]}))
        self.assertEqual(edits, [
            {"path": "a.py", "content": "A"},
            {"path": "b.py", "old": "x", "new": "y"},
        ])
        for bad in ({"path": "b.py", "old": "x"}, {"path": "b.py", "old": "", "new": "y"}, {"path": "b.py"}):
            with self.assertRaises(AgentError):
                parse_agent_response(json.dumps({"edits": [bad]}))

    def test_replacement_applies_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "v.py").write_text("def f():\n    return 1\n", encoding="utf-8")
            written = apply_edits(root, [
                {"path": "v.py", "old": "return 1", "new": "return 2"},
                {"path": "v.py", "old": "def f", "new": "def g"},
            ])
            self.assertEqual(written, ["v.py"])
            self.assertEqual((root / "v.py").read_text(encoding="utf-8"), "def g():\n    return 2\n")

    def test_bad_replacement_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "v.py").write_text("a a\n", encoding="utf-8")
            cases = [
                [{"path": "new.py", "content": "N"}, {"path": "v.py", "old": "a", "new": "b"}],  # twice
                [{"path": "new.py", "content": "N"}, {"path": "v.py", "old": "zzz", "new": "b"}],  # absent
                [{"path": "new.py", "content": "N"}, {"path": "gone.py", "old": "a", "new": "b"}],  # no file
            ]
            for edits in cases:
                with self.subTest(edits=edits[1]):
                    with self.assertRaises(AgentError):
                        apply_edits(root, edits)
                    self.assertFalse((root / "new.py").exists())
                    self.assertEqual((root / "v.py").read_text(encoding="utf-8"), "a a\n")


class _Server:
    """Loopback server answering with a scripted list of behaviours."""

    def __init__(self, script: list[str]) -> None:
        self.script = list(script)
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: object) -> None:
                return

            def do_POST(self) -> None:  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append(body)
                action = outer.script.pop(0)
                if action == "drop":
                    self.close_connection = True
                    self.connection.shutdown(2)
                    return
                if action in ("503", "400"):
                    self.send_response(int(action))
                    self.send_header("Content-Length", "4")
                    self.end_headers()
                    self.wfile.write(b"nope")
                    return
                if action == "stream":
                    chunks = ['{"summary": ', '"ok", "edits": []}']
                    lines = [f"data: {json.dumps({'choices': [{'delta': {'content': c}}]})}\n\n" for c in chunks]
                    payload = (": keep-alive\n\n" + "".join(lines) + "data: [DONE]\n\n").encode()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                payload = json.dumps({"choices": [{"message": {"content": '{"summary": "whole"}'}}]}).encode()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> str:
        self.thread.start()
        return f"http://127.0.0.1:{self.httpd.server_port}"

    def __exit__(self, *exc: object) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


MSGS = [{"role": "user", "content": "hi"}]


class CallTests(unittest.TestCase):
    def test_streamed_answer_is_joined(self) -> None:
        server = _Server(["stream"])
        with server as url:
            out = call_novita(MSGS, "k", base_url=url, timeout=5)
        self.assertEqual(out, '{"summary": "ok", "edits": []}')
        self.assertTrue(server.requests[0]["stream"])

    def test_whole_json_answer_still_read(self) -> None:
        server = _Server(["whole"])
        with server as url:
            self.assertEqual(call_novita(MSGS, "k", base_url=url, timeout=5), '{"summary": "whole"}')

    def test_no_stream_omits_flag(self) -> None:
        server = _Server(["whole"])
        with server as url:
            call_novita(MSGS, "k", base_url=url, timeout=5, stream=False)
        self.assertNotIn("stream", server.requests[0])

    def test_dropped_connection_and_5xx_are_retried(self) -> None:
        server = _Server(["drop", "503", "stream"])
        with server as url:
            out = call_novita(MSGS, "k", base_url=url, timeout=5, attempts=3)
        self.assertIn('"ok"', out)
        self.assertEqual(len(server.requests), 3)

    def test_gives_up_after_attempts(self) -> None:
        server = _Server(["drop", "drop"])
        with server as url:
            with self.assertRaisesRegex(AgentError, "after 2 attempt"):
                call_novita(MSGS, "k", base_url=url, timeout=5, attempts=2)

    def test_client_error_is_not_retried(self) -> None:
        server = _Server(["400", "stream"])
        with server as url:
            with self.assertRaisesRegex(AgentError, "HTTP 400"):
                call_novita(MSGS, "k", base_url=url, timeout=5, attempts=3)
        self.assertEqual(len(server.requests), 1)


class MemoryRootTests(unittest.TestCase):
    def _cfg(self, root: Path, text: str) -> Path:
        cfg = root / "specful.toml"
        cfg.write_text(text, encoding="utf-8")
        return cfg

    def test_absent_means_shared_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(load_memory_root(self._cfg(Path(tmp), "[store]\n")))

    def test_relative_to_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cfg = self._cfg(root, '[memory]\nroot = "./.cognee"\n')
            self.assertEqual(load_memory_root(cfg), root / ".cognee")

    def test_invalid_values(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for text in ('memory = 3\n', '[memory]\nroot = ""\n', '[memory]\nroot = 5\n'):
                with self.subTest(text=text), self.assertRaises(StoreError):
                    load_memory_root(self._cfg(Path(tmp), text))


if __name__ == "__main__":
    unittest.main()
