"""Run command-line coding agents, each in its own sandbox, with only the prompt."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import os
from pathlib import Path
import re
import signal
import subprocess
import threading
import time

from specful._utils import AGENT_ENV_DENYLIST, is_valid_id, load_toml_file, utc_now_iso
from specful.errors import AgentError
from specful.graders import Grader
from specful.project import Project
from specful.sandbox import Sandbox, create_sandbox


DEFAULT_TIMEOUT = 1800.0
_PLACEHOLDER_RE = re.compile(r"\{prompt\}|\{prompt_file\}")
_ID_LOCK = threading.Lock()


@dataclass
class AgentConfig:
    name: str
    command: list[str]
    timeout: float = DEFAULT_TIMEOUT


@dataclass
class Attempt:
    id: str
    problem_id: str
    agent: str
    status: str
    exit_code: int | None
    duration_seconds: float
    started_at: str
    sandbox_path: Path
    transcript_path: Path
    changed_paths: list[str]
    diff: str

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "problem_id": self.problem_id,
            "agent": self.agent,
            "status": self.status,
            "exit_code": self.exit_code,
            "duration_seconds": self.duration_seconds,
            "started_at": self.started_at,
            "sandbox_path": str(self.sandbox_path),
            "transcript_path": str(self.transcript_path),
            "changed_paths": list(self.changed_paths),
            "diff": self.diff,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Attempt":
        return cls(
            id=data["id"],
            problem_id=data["problem_id"],
            agent=data["agent"],
            status=data["status"],
            exit_code=data["exit_code"],
            duration_seconds=float(data["duration_seconds"]),
            started_at=data["started_at"],
            sandbox_path=Path(data["sandbox_path"]),
            transcript_path=Path(data["transcript_path"]),
            changed_paths=list(data["changed_paths"]),
            diff=data["diff"],
        )


def load_agents(config_path: str | Path) -> dict[str, AgentConfig]:
    """Read the [agents.<name>] tables from the config file."""
    data = load_toml_file(Path(config_path).resolve(), AgentError)
    table = data.get("agents", {})
    if not isinstance(table, dict):
        raise AgentError("[agents] must be a table")
    agents: dict[str, AgentConfig] = {}
    for name, cfg in table.items():
        if not is_valid_id(name):
            raise AgentError(f"invalid agent name: {name!r}")
        if not isinstance(cfg, dict):
            raise AgentError(f"[agents.{name}] must be a table")
        command = cfg.get("command")
        if (
            not isinstance(command, list)
            or not command
            or not all(isinstance(item, str) for item in command)
        ):
            raise AgentError(f"[agents.{name}].command must be a non-empty list of strings")
        if not any("{prompt}" in item or "{prompt_file}" in item for item in command):
            raise AgentError(
                f"[agents.{name}].command must use {{prompt}} or {{prompt_file}}"
            )
        timeout = cfg.get("timeout", DEFAULT_TIMEOUT)
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            raise AgentError(f"[agents.{name}].timeout must be a positive number")
        agents[name] = AgentConfig(name=name, command=list(command), timeout=float(timeout))
    return agents


def _agent_env(project: Project) -> dict[str, str]:
    env = dict(os.environ)
    env.update(project.env)
    return {
        k: v for k, v in env.items()
        if not k.startswith("SPECFUL_") and k not in AGENT_ENV_DENYLIST
    }


def _fill(command: list[str], prompt: str, prompt_file: Path) -> list[str]:
    values = {"{prompt}": prompt, "{prompt_file}": str(prompt_file)}
    return [_PLACEHOLDER_RE.sub(lambda m: values[m.group(0)], item) for item in command]


def _run_agent(command: list[str], cwd: Path, env: dict[str, str], timeout: float,
               transcript: Path) -> tuple[str, int | None]:
    with transcript.open("wb") as log:
        try:
            proc = subprocess.Popen(
                command,
                cwd=cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                shell=False,
                start_new_session=True,
            )
        except (OSError, ValueError) as exc:
            log.write(f"specful: could not start agent: {exc}\n".encode())
            return "failed", None
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_group(proc)
            log.flush()
            log.write(f"\nspecful: agent timed out after {timeout:g}s\n".encode())
            return "timeout", None
        # Stop anything the agent left running in the background.
        _kill_group(proc, wait=False)
    return ("finished" if code == 0 else "failed"), code


def _kill_group(proc: subprocess.Popen, wait: bool = True) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    except OSError:
        proc.kill()
    if wait:
        proc.wait()


def _execute(project: Project, grader: Grader, agent: AgentConfig, work: Path,
             attempt_id: str, sandbox: Sandbox, prompt: str | None) -> Attempt:
    text = grader.prompt if prompt is None else prompt
    prompt_file = work / "prompts" / f"{attempt_id}.md"
    prompt_file.parent.mkdir(parents=True, exist_ok=True)
    prompt_file.write_text(text, encoding="utf-8")
    transcript = work / "transcripts" / f"{attempt_id}.log"
    transcript.parent.mkdir(parents=True, exist_ok=True)

    started_at = utc_now_iso()
    start = time.monotonic()
    status, code = _run_agent(
        _fill(agent.command, text, prompt_file), sandbox.path, _agent_env(project),
        agent.timeout, transcript,
    )
    duration = time.monotonic() - start
    try:
        changed, diff = sandbox.changed_paths(), sandbox.diff()
    except Exception as exc:  # the agent broke its sandbox; record, don't raise
        with transcript.open("a", encoding="utf-8") as log:
            log.write(f"\nspecful: could not read sandbox changes: {exc}\n")
        changed, diff = [], ""
        if status == "finished":
            status = "failed"
    return Attempt(
        id=attempt_id,
        problem_id=grader.problem_id,
        agent=agent.name,
        status=status,
        exit_code=code,
        duration_seconds=duration,
        started_at=started_at,
        sandbox_path=sandbox.path,
        transcript_path=transcript,
        changed_paths=changed,
        diff=diff,
    )


def run_attempt(project: Project, grader: Grader, agent: AgentConfig,
                work_dir: str | Path, attempt_id: str,
                prompt: str | None = None) -> Attempt:
    """Create a sandbox, run one agent in it, record what it did."""
    work = Path(work_dir).resolve()
    sandbox = create_sandbox(project, grader.base_commit, work, attempt_id)
    return _execute(project, grader, agent, work, attempt_id, sandbox, prompt)


def next_attempt_ids(work_dir: Path, problem_id: str, agent_names: list[str]) -> list[str]:
    work = Path(work_dir).resolve()
    taken: set[str] = set()
    ids = []
    for name in agent_names:
        n = 1
        while True:
            candidate = f"{problem_id}-{name}-{n}"
            if (
                candidate not in taken
                and not (work / "sandboxes" / candidate).exists()
                and not (work / "transcripts" / f"{candidate}.log").exists()
            ):
                break
            n += 1
        taken.add(candidate)
        ids.append(candidate)
    return ids


def run_attempts(project: Project, grader: Grader, agents: list[AgentConfig],
                 work_dir: str | Path, prompt: str | None = None) -> list[Attempt]:
    """Run every agent at once, each in its own sandbox; keep the given order."""
    work = Path(work_dir).resolve()
    if not agents:
        return []
    with _ID_LOCK:
        ids = next_attempt_ids(work, grader.problem_id, [a.name for a in agents])
        # Reserve each id by creating its transcript before anything runs.
        (work / "transcripts").mkdir(parents=True, exist_ok=True)
        for attempt_id in ids:
            (work / "transcripts" / f"{attempt_id}.log").touch()

    def one(pair: tuple[AgentConfig, str]) -> Attempt:
        agent, attempt_id = pair
        return run_attempt(project, grader, agent, work, attempt_id, prompt)

    with ThreadPoolExecutor(max_workers=len(agents)) as pool:
        futures = [pool.submit(one, pair) for pair in zip(agents, ids)]
        outcomes = []
        for future in futures:
            try:
                outcomes.append(future.result())
            except Exception as exc:  # noqa: BLE001 - re-raised after all finish
                outcomes.append(exc)
    for outcome in outcomes:
        if isinstance(outcome, Exception):
            raise outcome
    return outcomes
