"""Record a dashboard session once, then replay it instantly on stage.

    python dashboard.py --record demo-replay/   # rehearse live; every answer is saved
    python dashboard.py --replay demo-replay/   # serve the saved answers in order

The tape holds the raw HTTP responses of /api/* and /graph. Each run
(POST /api/run) advances a step, so the report table and reviews follow the
story as recorded: before run 1 there are no attempts, after it one, and so on.
Anything that was not recorded is answered live.
"""

from __future__ import annotations

import base64
from http.server import BaseHTTPRequestHandler
import io
import json
from pathlib import Path
import threading
import time
from typing import Any

TAPE_FILE = "tape.json"


class Tape:
    def __init__(self, folder: Path, mode: str, delay: float = 1.5) -> None:
        self.path = Path(folder) / TAPE_FILE
        self.mode = mode
        self.delay = delay
        self.step = 0
        self.lock = threading.Lock()
        self.used: dict[str, int] = {}
        if mode == "replay":
            self.data: dict[str, Any] = json.loads(self.path.read_text(encoding="utf-8"))
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.data = {"gets": {}, "posts": {}}

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data), encoding="utf-8")
        tmp.replace(self.path)

    # GET: one answer per (step, url); replay falls back to earlier steps.
    def record_get(self, url: str, raw: bytes) -> None:
        with self.lock:
            self.data["gets"][f"{self.step}|{url}"] = base64.b64encode(raw).decode()
            self._save()

    def replay_get(self, url: str) -> bytes | None:
        with self.lock:
            for step in range(self.step, -1, -1):
                hit = self.data["gets"].get(f"{step}|{url}")
                if hit is not None:
                    return base64.b64decode(hit)
        return None

    # POST: answers per (url, body), served in the order they were recorded.
    def record_post(self, key: str, raw: bytes, advances: bool) -> None:
        with self.lock:
            self.data["posts"].setdefault(key, []).append(base64.b64encode(raw).decode())
            if advances:
                self.step += 1
            self._save()

    def replay_post(self, key: str, advances: bool) -> bytes | None:
        with self.lock:
            answers = self.data["posts"].get(key) or []
            if not answers:
                return None
            n = self.used.get(key, 0)
            self.used[key] = n + 1
            raw = base64.b64decode(answers[min(n, len(answers) - 1)])
            if advances:
                self.step += 1
            return raw


def _post_key(path: str, body: bytes) -> str:
    try:
        canon = json.dumps(json.loads(body.decode("utf-8") or "{}"), sort_keys=True)
    except (UnicodeDecodeError, json.JSONDecodeError):
        canon = body.decode("utf-8", "replace")
    return f"{path} {canon}"


def wrap_handler(base: type[BaseHTTPRequestHandler], tape: Tape) -> type[BaseHTTPRequestHandler]:
    """A handler that records to, or replays from, the tape."""

    class ReplayHandler(base):  # type: ignore[valid-type, misc]
        def _capture(self, call) -> bytes:
            real = self.wfile
            self.wfile = io.BytesIO()
            try:
                call()
                return self.wfile.getvalue()
            finally:
                captured = self.wfile.getvalue()
                self.wfile = real
                self.wfile.write(captured)

        def _taped(self) -> bool:
            path = self.path.split("?", 1)[0]
            return path.startswith("/api/") or path == "/graph"

        def do_GET(self) -> None:  # noqa: N802
            if not self._taped():
                return super().do_GET()
            if tape.mode == "replay":
                raw = tape.replay_get(self.path)
                if raw is not None:
                    self.wfile.write(raw)
                    self.close_connection = True
                    return
                return super().do_GET()
            raw = self._capture(super().do_GET)
            tape.record_get(self.path, raw)

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0") or 0)
            body = self.rfile.read(length) if length > 0 else b""
            self.rfile = io.BytesIO(body)
            path = self.path.split("?", 1)[0]
            key = _post_key(path, body)
            advances = path == "/api/run"
            if tape.mode == "replay":
                if advances:
                    time.sleep(tape.delay)
                raw = tape.replay_post(key, advances)
                if raw is not None:
                    self.wfile.write(raw)
                    self.close_connection = True
                    return
                return super().do_POST()
            raw = self._capture(super().do_POST)
            tape.record_post(key, raw, advances)

    return ReplayHandler
