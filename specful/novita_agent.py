"""Zero-dependency CLI coding agent backed by Novita AI's OpenAI-compatible API.

Configure in specful.toml as:
    [agents.novita]
    command = ["/abs/path/to/.venv/bin/python", "/abs/path/to/Specful-Agents/specful/novita_agent.py", "--prompt-file", "{prompt_file}"]
    timeout = 600

On a real-size repository, choose what the model sees and how big it may be:
    "--include", "app/", "--include", "AGENTS.md", "--max-context-kb", "200", "--max-file-kb", "64"
Answers are streamed (tokens keep the connection busy, so a slow model is not
cut off by an idle timeout) and retried on dropped connections and 5xx/429.
"""

from __future__ import annotations

import argparse
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

# Specful runs this file as a script (python /path/specful/novita_agent.py),
# so the repo root must be on sys.path for the specful imports below.
_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from specful._utils import validate_relative_path  # noqa: E402
from specful.errors import AgentError  # noqa: E402


DEFAULT_BASE_URL = "https://api.novita.ai/openai"
DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash"
_MAX_FILE_BYTES = 24 * 1024
_MAX_TOTAL_CONTEXT_BYTES = 64 * 1024
_FENCE_RE = re.compile(r"^```(?:json)?\s*\n(.*?)\n```\s*$", re.DOTALL)
_PRIORITY_EXTS = {".py", ".toml", ".html", ".md", ".txt", ".json"}
_DEFAULT_ATTEMPTS = 3


def load_api_key(env_file: Path | None = None) -> str:
    """Read NOVITA_API_KEY from the environment or fallback .env without logging it."""
    key = os.environ.get("NOVITA_API_KEY", "").strip()
    if key:
        return key
    candidate = env_file or (Path(__file__).resolve().parent.parent / ".env")
    if candidate.is_file():
        for raw_line in candidate.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == "NOVITA_API_KEY":
                val = v.strip().strip('"').strip("'")
                if val:
                    return val
    raise AgentError("NOVITA_API_KEY is not set in environment or .env")


def validate_base_url(base_url: str) -> str:
    """Allow HTTPS Novita endpoints (or loopback HTTP for offline tests)."""
    cleaned = base_url.strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme == "https" and parsed.netloc:
        return cleaned
    if parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost"):
        return cleaned
    raise AgentError(f"Unsupported Novita base URL scheme/host: {base_url!r}")


def _included(rel: str, include: list[str] | None) -> bool:
    """A path is included when it equals an entry or lies under an entry ending in '/'."""
    if not include:
        return True
    return any(rel == entry or (entry.endswith("/") and rel.startswith(entry)) for entry in include)


def collect_repo_context(
    cwd: Path,
    max_total_bytes: int = _MAX_TOTAL_CONTEXT_BYTES,
    include: list[str] | None = None,
    max_file_bytes: int = _MAX_FILE_BYTES,
) -> list[tuple[str, str]]:
    """Collect tracked text files inside cwd safely via git ls-files.

    `include` (paths, or folders ending in '/') limits the files to those;
    without it every tracked file is a candidate, as before.
    """
    proc = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=cwd,
        capture_output=True,
        shell=False,
        check=False,
    )
    if proc.returncode != 0:
        raise AgentError("novita_agent must run inside a git repository sandbox")

    rel_paths = [
        p.decode("utf-8", errors="surrogateescape")
        for p in proc.stdout.split(b"\x00")
        if p
    ]
    rel_paths = [p for p in rel_paths if _included(p, include)]
    rel_paths.sort(key=lambda p: (0 if Path(p).suffix in _PRIORITY_EXTS else 1, p))

    root = cwd.resolve()
    files: list[tuple[str, str]] = []
    total = 0
    for rel in rel_paths:
        target = (root / rel).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            continue
        size = target.stat().st_size
        if size > max_file_bytes or total + size > max_total_bytes:
            continue
        try:
            text = target.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        files.append((rel, text))
        total += size
    return files


def build_messages(prompt: str, files: list[tuple[str, str]]) -> list[dict[str, str]]:
    """Construct system + user chat messages for Novita's OpenAI-compatible API."""
    system_prompt = (
        "You are an automated coding agent running inside a sandbox git repository.\n"
        "Respond ONLY with a single JSON object (no markdown outside the JSON) of the form:\n"
        '{"summary": "<short explanation>", "edits": [ ... ]}\n'
        "Each edit is either a whole file:\n"
        '  {"path": "<relative/path>", "content": "<complete file text>"}\n'
        "or a replacement inside an existing file:\n"
        '  {"path": "<relative/path>", "old": "<exact text, occurring once>", "new": "<replacement>"}\n'
        "Rules:\n"
        "- Only edit files needed to solve the task.\n"
        "- Prefer replacements for large files; `old` must match the file exactly, including indentation.\n"
        "- Never use absolute paths or '..' in path."
    )
    sections = [f"## Task\n\n{prompt.strip()}"]
    if files:
        sections.append("## Repository Files")
        for rel, content in files:
            sections.append(f"### {rel}\n```\n{content}\n```")
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": "\n\n".join(sections)},
    ]


def parse_agent_response(raw_text: str) -> tuple[str, list[dict[str, str]]]:
    """Parse JSON edits from the model response, stripping optional code fences."""
    cleaned = raw_text.strip()
    fence = _FENCE_RE.match(cleaned)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise AgentError(f"Novita response was not valid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise AgentError("Novita response JSON must be an object")
    summary = str(payload.get("summary", "")).strip()
    edits = payload.get("edits", [])
    if not isinstance(edits, list):
        raise AgentError("Novita response 'edits' must be a list")
    validated: list[dict[str, str]] = []
    for item in edits:
        if not isinstance(item, dict):
            raise AgentError("Each edit entry must be an object")
        rel = item.get("path")
        if not isinstance(rel, str):
            raise AgentError("Each edit must have a string 'path'")
        if "content" in item:
            if not isinstance(item["content"], str):
                raise AgentError("Each edit must have string 'path' and 'content'")
            validated.append({"path": rel, "content": item["content"]})
        elif isinstance(item.get("old"), str) and isinstance(item.get("new"), str):
            if not item["old"]:
                raise AgentError("A replacement's 'old' text must not be empty")
            validated.append({"path": rel, "old": item["old"], "new": item["new"]})
        else:
            raise AgentError("Each edit needs 'content', or 'old' and 'new'")
    return summary, validated


def apply_edits(cwd: Path, edits: list[dict[str, str]]) -> list[str]:
    """Write validated relative file edits strictly inside cwd.

    All replacements are checked before anything is written, so a bad one
    leaves every file as it was.
    """
    root = cwd.resolve()
    written: list[str] = []
    planned: list[tuple[Path, str]] = []
    pending: dict[Path, str] = {}
    for item in edits:
        rel = validate_relative_path(item["path"], "edit path", AgentError)
        if rel == ".git" or rel.startswith(".git/"):
            raise AgentError(f"Refusing to modify git internals: {rel}")
        target = (root / rel).resolve()
        if not target.is_relative_to(root):
            raise AgentError(f"Edit path escapes sandbox: {rel}")
        if "content" in item:
            text = item["content"]
        else:
            if target not in pending and not target.is_file():
                raise AgentError(f"Replacement target does not exist: {rel}")
            current = pending.get(target)
            if current is None:
                current = target.read_text(encoding="utf-8")
            count = current.count(item["old"])
            if count != 1:
                raise AgentError(f"Replacement text occurs {count} times in {rel} (must be once)")
            text = current.replace(item["old"], item["new"])
        pending[target] = text
        planned.append((target, rel))
    for target, rel in planned:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(pending[target], encoding="utf-8")
        if rel not in written:
            written.append(rel)
    return written


def _report_usage(usage: Any) -> None:
    """Log token counts to stderr (Specful keeps it in the transcript), for cost tracking."""
    if isinstance(usage, dict):
        keep = {k: usage.get(k) for k in ("prompt_tokens", "completion_tokens", "total_tokens")}
        sys.stderr.write(f"novita-usage {json.dumps(keep)}\n")


def _read_stream(resp: Any) -> str:
    """Collect the message text from an OpenAI-style server-sent event stream."""
    parts: list[str] = []
    for raw in resp:
        line = raw.decode("utf-8", errors="replace").strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            break
        try:
            chunk = json.loads(data)
            if isinstance(chunk, dict) and chunk.get("usage"):
                _report_usage(chunk["usage"])
            delta = chunk["choices"][0].get("delta") or {}
        except (json.JSONDecodeError, KeyError, IndexError, TypeError, AttributeError):
            continue
        content = delta.get("content")
        if isinstance(content, str):
            parts.append(content)
    return "".join(parts)


def _read_whole(raw: str) -> str:
    try:
        data: dict[str, Any] = json.loads(raw)
        _report_usage(data.get("usage"))
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
        raise AgentError(f"Unexpected Novita response envelope: {exc}") from exc
    return content if isinstance(content, str) else ""


def call_novita(
    messages: list[dict[str, str]],
    api_key: str,
    model: str = DEFAULT_MODEL,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = 120.0,
    stream: bool = True,
    attempts: int = _DEFAULT_ATTEMPTS,
) -> str:
    """Call Novita's OpenAI-compatible chat completions endpoint via stdlib urllib.

    With `stream`, the answer arrives token by token, so the connection never
    sits idle while a slow model thinks (Novita closes idle requests after
    about three minutes); `timeout` is then the longest gap between tokens.
    Dropped connections, 429 and 5xx answers are retried, up to `attempts`
    tries in all. A server that ignores `stream` and answers with one JSON
    body is read as before.
    """
    endpoint = f"{validate_base_url(base_url)}/v1/chat/completions"
    request_body: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
    }
    if stream:
        request_body["stream"] = True
        request_body["stream_options"] = {"include_usage": True}
    body = json.dumps(request_body).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
        "User-Agent": "specful-novita-agent/1.0",
    }
    if stream:
        headers["Accept"] = "text/event-stream"

    last_error = "no attempt made"
    for attempt in range(1, max(1, attempts) + 1):
        req = Request(endpoint, data=body, headers=headers, method="POST")
        try:
            with urlopen(req, timeout=timeout) as resp:  # noqa: S310 - HTTPS/loopback validated above
                if "text/event-stream" in (resp.headers.get("Content-Type") or ""):
                    content = _read_stream(resp)
                else:
                    content = _read_whole(resp.read().decode("utf-8", errors="replace"))
        except HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            if exc.code != 429 and exc.code < 500:
                raise AgentError(f"Novita HTTP {exc.code}: {err_body[:300]}") from exc
            last_error = f"HTTP {exc.code}: {err_body[:300]}"
        except URLError as exc:
            last_error = f"request failed: {exc.reason}"
        except (HTTPException, OSError) as exc:
            last_error = f"connection error: {exc}"
        else:
            if content.strip():
                return content
            last_error = "empty message"
        if attempt < attempts:
            sys.stderr.write(f"novita-agent: attempt {attempt} failed ({last_error}); retrying\n")
    raise AgentError(f"Novita failed after {attempts} attempt(s): {last_error}")


def run_novita_agent(
    prompt: str,
    cwd: Path,
    model: str | None = None,
    base_url: str | None = None,
    env_file: Path | None = None,
    include: list[str] | None = None,
    max_context_bytes: int = _MAX_TOTAL_CONTEXT_BYTES,
    max_file_bytes: int = _MAX_FILE_BYTES,
    stream: bool = True,
) -> tuple[str, list[str]]:
    """Run one Novita fix cycle inside cwd and return (summary, changed_paths)."""
    api_key = load_api_key(env_file=env_file)
    chosen_model = (model or os.environ.get("NOVITA_MODEL") or DEFAULT_MODEL).strip()
    chosen_url = (base_url or os.environ.get("NOVITA_BASE_URL") or DEFAULT_BASE_URL).strip()
    files = collect_repo_context(
        cwd, max_total_bytes=max_context_bytes, include=include, max_file_bytes=max_file_bytes
    )
    messages = build_messages(prompt, files)
    raw = call_novita(
        messages, api_key=api_key, model=chosen_model, base_url=chosen_url, stream=stream
    )
    summary, edits = parse_agent_response(raw)
    written = apply_edits(cwd, edits)
    return summary, written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Specful coding agent powered by Novita AI")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--prompt", help="Prompt text")
    group.add_argument("--prompt-file", type=Path, help="Path to prompt file")
    parser.add_argument("--model", default=None, help=f"Novita model id (default: {DEFAULT_MODEL})")
    parser.add_argument("--base-url", default=None, help=f"Base URL (default: {DEFAULT_BASE_URL})")
    parser.add_argument("--include", action="append", default=None, metavar="PATH",
                        help="send only these tracked files (a folder ends in '/'); repeatable")
    parser.add_argument("--max-context-kb", type=int, default=_MAX_TOTAL_CONTEXT_BYTES // 1024,
                        help="total file context sent to the model, in KiB")
    parser.add_argument("--max-file-kb", type=int, default=_MAX_FILE_BYTES // 1024,
                        help="skip files larger than this, in KiB")
    parser.add_argument("--no-stream", action="store_true", help="ask for one JSON answer instead of a stream")
    args = parser.parse_args(argv)
    if args.max_context_kb <= 0 or args.max_file_kb <= 0:
        parser.error("--max-context-kb and --max-file-kb must be positive")

    prompt = args.prompt if args.prompt is not None else args.prompt_file.read_text(encoding="utf-8")
    try:
        summary, written = run_novita_agent(
            prompt=prompt,
            cwd=Path.cwd(),
            model=args.model,
            base_url=args.base_url,
            include=args.include,
            max_context_bytes=args.max_context_kb * 1024,
            max_file_bytes=args.max_file_kb * 1024,
            stream=not args.no_stream,
        )
    except AgentError as exc:
        sys.stderr.write(f"novita-agent error: {exc}\n")
        return 1

    if summary:
        print(summary)
    print(f"edited files: {', '.join(written) if written else 'none'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
