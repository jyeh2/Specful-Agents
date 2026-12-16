"""Zero-dependency local web viewer for Specful CLI outputs and Cognee memory.

Runs strictly on 127.0.0.1 and delegates all actions to `python -m specful`.
"""

from __future__ import annotations

import argparse
import html
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any
from urllib.parse import parse_qs, urlparse

from specful._utils import is_valid_id
from specful.agents import load_agents
from specful._utils import load_toml_file
from specful.config import load_paths
from specful.graders import GraderStore, leaked_strings, problem_folder
from specful.memory import load_hints
from specful.validate import load_report
from specful.errors import SpecfulError
from specful.project import load_project

REPO_ROOT = Path(__file__).resolve().parent
HTML_PATH = REPO_ROOT / "dashboard" / "index.html"
DATA_DIR = REPO_ROOT / "data"
_CHECKPOINT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
_MAX_BODY_BYTES = 64 * 1024


def default_config_path() -> Path:
    """Prefer ../specful.toml when present, matching Track 2's layout."""
    parent_cfg = (REPO_ROOT.parent / "specful.toml").resolve()
    if parent_cfg.is_file():
        return parent_cfg
    return (REPO_ROOT / "specful.toml").resolve()


def run_specful(
    config_path: Path,
    args: list[str],
    timeout: float = 60,
) -> tuple[int, str, str]:
    """Invoke `python -m specful --config <config> ...` without a shell."""
    cmd = [sys.executable, "-m", "specful", "--config", str(config_path), *args]
    try:
        proc = subprocess.run(
            cmd,
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            shell=False,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired:
        return 124, "", f"specful timed out after {timeout}s"
    except OSError as exc:
        return 127, "", f"failed to run specful: {exc}"


def split_prompt_lessons(prompt_text: str) -> tuple[str, list[str]]:
    """Separate the base prompt from recalled Cognee lessons when present."""
    marker = "\n\n## Lessons from earlier reviews\n\n"
    if marker not in prompt_text:
        return prompt_text, []
    base, rest = prompt_text.split(marker, 1)
    lessons = [
        line[2:].strip() if line.startswith("- ") else line.strip()
        for line in rest.splitlines()
        if line.strip()
    ]
    return base, lessons


def list_checkpoint_files() -> list[dict[str, str]]:
    """List data/checkpoint_*.md files safely without exposing private content."""
    if not DATA_DIR.is_dir():
        return []
    items: list[dict[str, str]] = []
    for path in sorted(DATA_DIR.glob("checkpoint_*.md")):
        if not path.is_file():
            continue
        cid = path.stem.removeprefix("checkpoint_")
        if not _CHECKPOINT_ID_RE.match(cid):
            continue
        first_line = path.read_text(encoding="utf-8", errors="replace").splitlines()[:1]
        header_id = cid
        if first_line and first_line[0].startswith("checkpoint: "):
            candidate = first_line[0].split("checkpoint: ", 1)[1].strip()
            if _CHECKPOINT_ID_RE.match(candidate):
                header_id = candidate
        items.append({"id": header_id, "file": path.name})
    return items


_CODE_PATH_RE = re.compile(r"`([\w./-]+\.(?:py|html|js|ts|toml|json|cfg|txt))`")
_MAX_CODE_BYTES = 40_000


def problem_code(project_path: Path, grader: Any, limit: int = 3) -> list[dict[str, str]]:
    """Project files the prompt names (in backticks), as they are at the base commit.

    Read-only, straight from git. Grader files are never returned: they are not
    in the project's history, and their names are skipped as well.
    """
    hidden = {f.dest for f in grader.files} | {Path(str(f.src)).name for f in grader.files}
    found: list[dict[str, str]] = []
    for rel in dict.fromkeys(_CODE_PATH_RE.findall(grader.prompt)):
        if len(found) >= limit:
            break
        if rel in hidden or Path(rel).name in hidden or rel.startswith(("/", "..")) or "/../" in rel:
            continue
        proc = subprocess.run(
            ["git", "show", f"{grader.base_commit}:{rel}"],
            cwd=project_path, capture_output=True, text=True, check=False,
        )
        if proc.returncode != 0 or len(proc.stdout) > _MAX_CODE_BYTES:
            continue
        found.append({"path": rel, "text": proc.stdout})
    return found


class DashboardBackend:
    """Backend service backing the Specful local web dashboard."""

    def __init__(self, config_path: Path, run_timeout: float = 1800) -> None:
        self.config_path = Path(config_path).resolve()
        self.run_timeout = run_timeout

    def get_meta(self) -> dict[str, Any]:
        exists = self.config_path.is_file()
        project_name = ""
        agents: list[str] = []
        error = ""
        if exists:
            try:
                proj = load_project(self.config_path)
                project_name = proj.name
            except SpecfulError as exc:
                error = str(exc)
            try:
                agents = sorted(load_agents(self.config_path).keys())
            except SpecfulError as exc:
                error = error or str(exc)
        else:
            error = f"Config not found: {self.config_path}"

        datasets = (
            [f"{project_name}-{k}" for k in ("verdicts", "notes", "checkpoints")]
            if project_name
            else []
        )
        return {
            "config_path": str(self.config_path),
            "config_exists": exists,
            "project_name": project_name,
            "agents": agents,
            "datasets": datasets,
            "checkpoints": list_checkpoint_files(),
            "error": error,
        }

    def get_problems(self) -> tuple[int, Any]:
        rc, out, err = run_specful(self.config_path, ["problems", "--json"])
        if rc != 0:
            return HTTPStatus.BAD_REQUEST, {"error": err.strip() or out.strip() or "problems failed"}
        return HTTPStatus.OK, {"problems": json.loads(out)}

    def get_report(self, problem_id: str) -> tuple[int, Any]:
        if not is_valid_id(problem_id):
            return HTTPStatus.BAD_REQUEST, {"error": f"invalid problem id: {problem_id!r}"}
        rc, out, err = run_specful(self.config_path, ["report", problem_id, "--json"])
        if rc != 0:
            return HTTPStatus.BAD_REQUEST, {"error": err.strip() or out.strip() or "report failed"}
        return HTTPStatus.OK, json.loads(out)

    def get_attempt(self, attempt_id: str) -> tuple[int, Any]:
        if not is_valid_id(attempt_id):
            return HTTPStatus.BAD_REQUEST, {"error": f"invalid attempt id: {attempt_id!r}"}
        rc, out, err = run_specful(self.config_path, ["show", attempt_id, "--json"])
        if rc != 0:
            return HTTPStatus.BAD_REQUEST, {"error": err.strip() or out.strip() or "show failed"}
        data = json.loads(out)

        p_rc, p_out, _ = run_specful(self.config_path, ["show", attempt_id, "--prompt"])
        prompt_text = p_out if p_rc == 0 else ""
        base_prompt, lessons = split_prompt_lessons(prompt_text)

        t_rc, t_out, _ = run_specful(self.config_path, ["show", attempt_id, "--transcript"])
        transcript = t_out if t_rc == 0 else ""

        data["prompt_text"] = prompt_text
        data["base_prompt"] = base_prompt
        data["recalled_lessons"] = lessons
        data["transcript"] = transcript
        return HTTPStatus.OK, data

    def get_graph(self, kind: str) -> tuple[int, bytes | dict[str, Any]]:
        """Cognee's knowledge graph for one memory dataset, as an HTML page."""
        if kind not in ("verdicts", "notes", "checkpoints"):
            return HTTPStatus.BAD_REQUEST, {"error": f"unknown memory kind: {kind!r}"}
        try:
            _, work = load_paths(self.config_path)
        except SpecfulError as exc:
            return HTTPStatus.BAD_REQUEST, {"error": str(exc)}
        out = work / f"graph-{kind}.html"
        rc, stdout, err = run_specful(self.config_path, ["graph", kind, "--out", str(out)])
        if rc != 0 or not out.is_file():
            msg = (stdout.strip() or err.strip().splitlines()[-1:] or ["graph failed"])
            return HTTPStatus.NOT_FOUND, {"error": msg if isinstance(msg, str) else msg[0]}
        return HTTPStatus.OK, out.read_bytes()

    def get_spec(self, problem_id: str) -> tuple[int, Any]:
        """The problem's spec: what the agent sees, and what the grader keeps hidden.

        Hidden tests are listed by name, kind and result only; grader code and
        file locations are never sent to the page.
        """
        if not is_valid_id(problem_id):
            return HTTPStatus.BAD_REQUEST, {"error": f"invalid problem id: {problem_id!r}"}
        try:
            project = load_project(self.config_path)
            graders_root, _ = load_paths(self.config_path)
            grader = GraderStore(graders_root, project).load(problem_id)
            hints = load_hints(grader)
            report = load_report(graders_root, problem_id)
            # Optional [predicates]: a public, formal statement per test, for display only.
            table = load_toml_file(problem_folder(grader) / "grader.toml", SpecfulError).get("predicates")
            predicates = {k: v for k, v in (table or {}).items() if isinstance(v, str)} if isinstance(table, dict) else {}
        except SpecfulError as exc:
            return HTTPStatus.BAD_REQUEST, {"error": str(exc)}
        old = report.results if report else {}
        tests = [
            {"test": t, "kind": kind, "old": old.get(t, ""), "hint": hints.get(t, ""),
             "predicate": predicates.get(t, "")}
            for kind, names in (("behaviour", grader.behaviour_tests), ("target", grader.target_tests))
            for t in names
        ]
        code = problem_code(project.path, grader)
        public_text = "\n".join([grader.prompt, *hints.values(), *predicates.values()])
        leaks = leaked_strings(public_text, grader.all_tests, grader.files)
        return HTTPStatus.OK, {
            "id": grader.problem_id,
            "title": grader.title,
            "base_commit": grader.base_commit,
            "prompt": grader.prompt,
            "hints": [h for h in hints.values() if h],
            "tests": tests,
            "validation": report.to_dict() if report else None,
            "leak_check": {"passed": not leaks, "count": len(leaks)},
            "code": code,
        }

    def post_validate(self, body: dict[str, Any]) -> tuple[int, Any]:
        problem_id = body.get("problem", "")
        if not is_valid_id(problem_id):
            return HTTPStatus.BAD_REQUEST, {"error": f"invalid problem id: {problem_id!r}"}
        rc, out, err = run_specful(self.config_path, ["validate", problem_id], timeout=600)
        if rc not in (0, 1):
            return HTTPStatus.BAD_REQUEST, {"error": err.strip() or out.strip() or "validate failed"}
        return HTTPStatus.OK, {"valid": rc == 0, "output": out.strip()}

    def post_run(self, body: dict[str, Any]) -> tuple[int, Any]:
        problem_id = body.get("problem", "")
        raw_agents = body.get("agents", [])
        if not is_valid_id(problem_id):
            return HTTPStatus.BAD_REQUEST, {"error": f"invalid problem id: {problem_id!r}"}
        if not isinstance(raw_agents, list) or not raw_agents or not all(
            isinstance(a, str) and is_valid_id(a) for a in raw_agents
        ):
            return HTTPStatus.BAD_REQUEST, {"error": "agents must be a non-empty list of agent ids"}
        try:
            configured = load_agents(self.config_path)
        except SpecfulError as exc:
            return HTTPStatus.BAD_REQUEST, {"error": str(exc)}
        unknown = [a for a in raw_agents if a not in configured]
        if unknown:
            return HTTPStatus.BAD_REQUEST, {"error": f"unknown agent(s): {', '.join(unknown)}"}

        rc, out, err = run_specful(
            self.config_path,
            ["run", problem_id, "--agents", ",".join(raw_agents)],
            timeout=self.run_timeout,
        )
        if rc != 0:
            return HTTPStatus.BAD_REQUEST, {"error": err.strip() or out.strip() or "run failed"}
        return HTTPStatus.OK, {"output": out.strip(), "stderr": err.strip()}

    def post_ask(self, body: dict[str, Any]) -> tuple[int, Any]:
        question = body.get("question", "")
        if not isinstance(question, str) or not question.strip():
            return HTTPStatus.BAD_REQUEST, {"error": "question must be a non-empty string"}
        rc, out, err = run_specful(
            self.config_path, ["ask", question.strip(), "--json"], timeout=120
        )
        if rc != 0:
            return HTTPStatus.BAD_REQUEST, {"error": err.strip() or out.strip() or "ask failed"}
        return HTTPStatus.OK, {"answers": json.loads(out)}

    def post_feedback(self, body: dict[str, Any]) -> tuple[int, Any]:
        attempt_id = body.get("attempt", "")
        note = body.get("note", "")
        if not is_valid_id(attempt_id):
            return HTTPStatus.BAD_REQUEST, {"error": f"invalid attempt id: {attempt_id!r}"}
        if not isinstance(note, str) or not note.strip():
            return HTTPStatus.BAD_REQUEST, {"error": "note must be a non-empty string"}
        rc, out, err = run_specful(
            self.config_path, ["feedback", attempt_id, note.strip()], timeout=120
        )
        if rc != 0:
            return HTTPStatus.BAD_REQUEST, {"error": err.strip() or out.strip() or "feedback failed"}
        return HTTPStatus.OK, {"output": out.strip()}

    def get_checkpoint(self, cid: str) -> tuple[int, Any]:
        if not _CHECKPOINT_ID_RE.match(cid):
            return HTTPStatus.BAD_REQUEST, {"error": f"invalid checkpoint id: {cid!r}"}

        excerpt = ""
        candidate = (DATA_DIR / f"checkpoint_{cid}.md").resolve()
        if DATA_DIR.is_dir() and candidate.is_relative_to(DATA_DIR.resolve()) and candidate.is_file():
            excerpt = candidate.read_text(encoding="utf-8", errors="replace")

        explain_out = ""
        explain_err = ""
        try:
            proc = subprocess.run(
                ["entire", "checkpoint", "explain", cid],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
                shell=False,
                check=False,
            )
            if proc.returncode == 0:
                explain_out = proc.stdout
            else:
                explain_err = proc.stderr.strip() or proc.stdout.strip()
        except OSError as exc:
            explain_err = f"entire CLI unavailable: {exc}"
        except subprocess.TimeoutExpired:
            explain_err = "entire checkpoint explain timed out"

        return HTTPStatus.OK, {
            "id": cid,
            "excerpt": excerpt,
            "explain": explain_out,
            "explain_error": explain_err,
        }


def make_handler(backend: DashboardBackend) -> type[BaseHTTPRequestHandler]:
    """Bind a DashboardBackend into an HTTP request handler class."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            sys.stderr.write(f"[dashboard] {fmt % args}\n")

        def _send_json(self, status: int, payload: Any) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self) -> None:
            if not HTML_PATH.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "dashboard/index.html missing"})
                return
            body = HTML_PATH.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self) -> dict[str, Any] | None:
            raw_len = self.headers.get("Content-Length", "0")
            try:
                length = int(raw_len)
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid Content-Length"})
                return None
            if length < 0 or length > _MAX_BODY_BYTES:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "request body too large"})
                return None
            raw = self.rfile.read(length) if length else b"{}"
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"invalid JSON: {exc}"})
                return None
            if not isinstance(parsed, dict):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "JSON body must be an object"})
                return None
            return parsed

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            if parsed.path == "/":
                self._send_html()
                return
            if parsed.path == "/graph":
                status, data = backend.get_graph((qs.get("kind") or ["verdicts"])[0])
                if isinstance(data, bytes):
                    self.send_response(status)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(data)
                else:
                    page = (
                        "<!DOCTYPE html><meta charset=utf-8><title>Memory graph</title>"
                        "<body style='font:15px system-ui;padding:40px'><h2>No graph yet</h2><p>"
                        + html.escape(str(data.get("error", "")))
                        + "</p><p>Run an agent first, then reload this page.</p>"
                    ).encode("utf-8")
                    self.send_response(status)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(page)))
                    self.end_headers()
                    self.wfile.write(page)
                return
            if parsed.path == "/api/meta":
                self._send_json(HTTPStatus.OK, backend.get_meta())
                return
            if parsed.path == "/api/problems":
                status, data = backend.get_problems()
                self._send_json(status, data)
                return
            if parsed.path == "/api/report":
                pid = (qs.get("problem") or [""])[0]
                status, data = backend.get_report(pid)
                self._send_json(status, data)
                return
            if parsed.path == "/api/attempt":
                aid = (qs.get("id") or [""])[0]
                status, data = backend.get_attempt(aid)
                self._send_json(status, data)
                return
            if parsed.path == "/api/spec":
                pid = (qs.get("problem") or [""])[0]
                status, data = backend.get_spec(pid)
                self._send_json(status, data)
                return
            if parsed.path == "/api/checkpoint":
                cid = (qs.get("id") or [""])[0]
                status, data = backend.get_checkpoint(cid)
                self._send_json(status, data)
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            body = self._read_json_body()
            if body is None:
                return
            if parsed.path == "/api/validate":
                status, data = backend.post_validate(body)
                self._send_json(status, data)
                return
            if parsed.path == "/api/run":
                status, data = backend.post_run(body)
                self._send_json(status, data)
                return
            if parsed.path == "/api/ask":
                status, data = backend.post_ask(body)
                self._send_json(status, data)
                return
            if parsed.path == "/api/feedback":
                status, data = backend.post_feedback(body)
                self._send_json(status, data)
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    return Handler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Local dashboard for Specful CLI")
    parser.add_argument(
        "--config",
        type=Path,
        default=default_config_path(),
        help="Path to specful.toml (defaults to ../specful.toml if present)",
    )
    parser.add_argument("--port", type=int, default=8765, help="Port on 127.0.0.1")
    tape_group = parser.add_mutually_exclusive_group()
    tape_group.add_argument("--record", type=Path, metavar="DIR", help="run live and save every answer to DIR")
    tape_group.add_argument("--replay", type=Path, metavar="DIR", help="serve the answers saved in DIR, in order")
    parser.add_argument("--replay-delay", type=float, default=1.5, help="seconds a replayed run takes")
    args = parser.parse_args(argv)

    backend = DashboardBackend(args.config)
    handler = make_handler(backend)
    mode = ""
    if args.record or args.replay:
        from dashboard_replay import Tape, wrap_handler  # noqa: PLC0415

        mode = "record" if args.record else "replay"
        handler = wrap_handler(handler, Tape(args.record or args.replay, mode, args.replay_delay))
    server = ThreadingHTTPServer(("127.0.0.1", args.port), handler)
    print(f"Specful dashboard listening at http://127.0.0.1:{args.port} (config: {backend.config_path})"
          + (f" [{mode}: {args.record or args.replay}]" if mode else ""))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
