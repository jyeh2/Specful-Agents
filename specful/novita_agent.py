"""Zero-dependency CLI coding agent backed by Novita AI's OpenAI-compatible API.

Configure in specful.toml as:
    [agents.novita]
    command = ["/abs/path/to/.venv/bin/python", "/abs/path/to/Specful-Agents/specful/novita_agent.py", "--prompt-file", "{prompt_file}"]
    timeout = 600
"""

from __future__ import annotations

import argparse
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


def collect_repo_context(
    cwd: Path,
    max_total_bytes: int = _MAX_TOTAL_CONTEXT_BYTES,
) -> list[tuple[str, str]]:
    """Collect tracked text files inside cwd safely via git ls-files."""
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
    rel_paths.sort(key=lambda p: (0 if Path(p).suffix in _PRIORITY_EXTS else 1, p))

    root = cwd.resolve()
    files: list[tuple[str, str]] = []
    total = 0
    for rel in rel_paths:
        target = (root / rel).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            continue
        size = target.stat().st_size
        if size > _MAX_FILE_BYTES or total + size > max_total_bytes:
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
        '{"summary": "<short explanation>", "edits": [{"path": "<relative/path>", "content": "<complete updated file text>"}]}\n'
        "Rules:\n"
        "- Only edit files needed to solve the task.\n"
        "- Provide the complete file content for every edited or created file.\n"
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
        content = item.get("content")
        if not isinstance(rel, str) or not isinstance(content, str):
            raise AgentError("Each edit must have string 'path' and 'content'")
        validated.append({"path": rel, "content": content})
    return summary, validated


def apply_edits(cwd: Path, edits: list[dict[str, str]]) -> list[str]:
    """Write validated relative file edits strictly inside cwd."""
    root = cwd.resolve()
    written: list[str] = []
    for item in edits:
        rel = validate_relative_path(item["path"], "edit path", AgentError)
        if rel == ".git" or rel.startswith(".git/"):
            raise AgentError(f"Refusing to modify git internals: {rel}")
        target = (root / rel).resolve()
        if not target.is_relative_to(root):
            raise AgentError(f"Edit path escapes sandbox: {rel}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(item["content"], encoding="utf-8")
        written.append(rel)
    return written


def call_novita(
    messages: list[dict[str, str]],
    api_key: str,
    model: str = DEFAULT_MODEL,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = 120.0,
) -> str:
    """Call Novita's OpenAI-compatible chat completions endpoint via stdlib urllib."""
    endpoint = f"{validate_base_url(base_url)}/v1/chat/completions"
    body = json.dumps(
        {
            "model": model,
            "messages": messages,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
        }
    ).encode("utf-8")
    req = Request(
        endpoint,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "specful-novita-agent/1.0",
        },
        method="POST",
    )
    try:
        with urlopen(req, timeout=timeout) as resp:  # noqa: S310 - HTTPS/loopback validated above
            raw = resp.read().decode("utf-8", errors="replace")
    except HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise AgentError(f"Novita HTTP {exc.code}: {err_body[:300]}") from exc
    except URLError as exc:
        raise AgentError(f"Novita request failed: {exc.reason}") from exc

    try:
        data: dict[str, Any] = json.loads(raw)
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
        raise AgentError(f"Unexpected Novita response envelope: {exc}") from exc
    if not isinstance(content, str) or not content.strip():
        raise AgentError("Novita returned an empty message")
    return content


def run_novita_agent(
    prompt: str,
    cwd: Path,
    model: str | None = None,
    base_url: str | None = None,
    env_file: Path | None = None,
) -> tuple[str, list[str]]:
    """Run one Novita fix cycle inside cwd and return (summary, changed_paths)."""
    api_key = load_api_key(env_file=env_file)
    chosen_model = (model or os.environ.get("NOVITA_MODEL") or DEFAULT_MODEL).strip()
    chosen_url = (base_url or os.environ.get("NOVITA_BASE_URL") or DEFAULT_BASE_URL).strip()
    files = collect_repo_context(cwd)
    messages = build_messages(prompt, files)
    raw = call_novita(messages, api_key=api_key, model=chosen_model, base_url=chosen_url)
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
    args = parser.parse_args(argv)

    prompt = args.prompt if args.prompt is not None else args.prompt_file.read_text(encoding="utf-8")
    try:
        summary, written = run_novita_agent(
            prompt=prompt,
            cwd=Path.cwd(),
            model=args.model,
            base_url=args.base_url,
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
