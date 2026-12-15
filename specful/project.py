"""Target project connector and Django test runner."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import subprocess

from specful._utils import load_toml_file, run_process, validate_relative_path
from specful.errors import ProjectError


_SINGLE_LINE_TEST_RE = re.compile(r"^(\S+)\s+\(([^()]+)\)\s+\.\.\.\s+(.+?)\s*$")
_HEADER_LINE_TEST_RE = re.compile(r"^(\S+)\s+\(([^()]+)\)\s*$")
_OUTCOME_LINE_RE = re.compile(r"^(?:.*\s)?\.\.\.\s+(.+?)\s*$")


@dataclass
class TestRun:
    """Result of running selected tests against a project checkout."""

    results: dict[str, str]
    exit_code: int | None
    output: str
    duration_seconds: float
    timed_out: bool


@dataclass
class Project:
    """Configured target codebase."""

    name: str
    path: Path
    framework: str
    test_command: list[str]
    copy_untracked: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)

    def run_tests(
        self,
        test_ids: list[str],
        cwd: Path | None = None,
        timeout: float = 600,
    ) -> TestRun:
        """Run the given dotted test method ids and parse Django -v 2 output."""
        if not isinstance(test_ids, list) or not test_ids:
            raise ProjectError("test_ids must be a non-empty list")
        for tid in test_ids:
            if not isinstance(tid, str):
                raise ProjectError(f"Invalid test id: {tid!r}")
            parts = tid.split(".")
            if len(parts) < 3 or any(not p for p in parts):
                raise ProjectError(f"Test id must have at least three dotted parts: {tid}")

        work_cwd = self.path if cwd is None else Path(cwd)
        if not work_cwd.is_dir():
            raise ProjectError(f"Test working directory does not exist: {work_cwd}")

        merged_env = dict(os.environ)
        merged_env.update(self.env)

        cmd = list(self.test_command) + list(test_ids)
        try:
            exit_code, output, duration, timed_out = run_process(
                cmd, cwd=work_cwd, env=merged_env, timeout=timeout
            )
        except OSError as exc:
            raise ProjectError(f"Failed to run test command: {exc}") from exc

        results = _parse_django_output(output, test_ids, timed_out=timed_out)
        return TestRun(
            results=results,
            exit_code=exit_code,
            output=output,
            duration_seconds=duration,
            timed_out=timed_out,
        )


def _map_outcome(outcome: str) -> str:
    stripped = outcome.strip()
    if stripped == "ok":
        return "pass"
    if stripped == "FAIL":
        return "fail"
    if stripped == "ERROR":
        return "error"
    if stripped.startswith("skipped"):
        return "skip"
    return "error"


def _parse_django_output(
    output: str, test_ids: list[str], timed_out: bool
) -> dict[str, str]:
    requested = set(test_ids)
    parsed: dict[str, str] = {}
    setupclass_errors: set[str] = set()

    lines = output.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].rstrip("\r")
        match = _SINGLE_LINE_TEST_RE.match(line)
        if match:
            method, target, outcome = match.groups()
            _record_line(method, target, outcome, requested, parsed, setupclass_errors)
            i += 1
            continue

        header_match = _HEADER_LINE_TEST_RE.match(line)
        if header_match and i + 1 < len(lines):
            next_line = lines[i + 1].rstrip("\r")
            outcome_match = _OUTCOME_LINE_RE.match(next_line)
            if outcome_match and not _SINGLE_LINE_TEST_RE.match(next_line) and not _HEADER_LINE_TEST_RE.match(next_line):
                method, target = header_match.groups()
                outcome = outcome_match.group(1)
                _record_line(method, target, outcome, requested, parsed, setupclass_errors)
                i += 2
                continue
        i += 1

    fallback_status = "error" if timed_out else "missing"
    results: dict[str, str] = {}
    for tid in test_ids:
        if tid in parsed:
            results[tid] = parsed[tid]
        else:
            cls_id = tid.rsplit(".", 1)[0]
            if cls_id in setupclass_errors:
                results[tid] = "error"
            else:
                results[tid] = fallback_status
    return results


def _record_line(
    method: str,
    target: str,
    outcome: str,
    requested: set[str],
    parsed: dict[str, str],
    setupclass_errors: set[str],
) -> None:
    if method == "setUpClass":
        setupclass_errors.add(target)
        return
    if target in requested:
        parsed[target] = _map_outcome(outcome)
        return
    candidate = f"{target}.{method}"
    if candidate in requested:
        parsed[candidate] = _map_outcome(outcome)


def _check_git_toplevel(project_path: Path) -> None:
    if not project_path.is_dir():
        raise ProjectError(f"Project path does not exist: {project_path}")
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=project_path,
            capture_output=True,
            text=True,
            shell=False,
            check=False,
        )
    except OSError as exc:
        raise ProjectError(f"Failed to check git repository at {project_path}: {exc}") from exc
    if proc.returncode != 0:
        raise ProjectError(f"Project path is not a git repository: {project_path}")
    toplevel = Path(proc.stdout.strip()).resolve()
    if toplevel != project_path:
        raise ProjectError(
            f"Project path must be the top folder of a git repository: {project_path}"
        )


def load_project(config_path: str | Path) -> Project:
    """Load and validate a [project] configuration from a TOML file."""
    cfg_path = Path(config_path).resolve()
    data = load_toml_file(cfg_path, ProjectError)
    proj = data.get("project")
    if not isinstance(proj, dict):
        raise ProjectError("Missing [project] table in config")

    for key in ("name", "path", "framework", "test_command"):
        if key not in proj:
            raise ProjectError(f"Missing required key [project].{key}")

    name = proj["name"]
    if not isinstance(name, str) or not name:
        raise ProjectError("[project].name must be a non-empty string")

    raw_path = proj["path"]
    if not isinstance(raw_path, str) or not raw_path:
        raise ProjectError("[project].path must be a non-empty string")
    p = Path(raw_path)
    resolved_path = (p if p.is_absolute() else (cfg_path.parent / p)).resolve()
    _check_git_toplevel(resolved_path)

    framework = proj["framework"]
    if framework != "django":
        raise ProjectError(f"Unsupported framework: {framework!r}")

    test_command = proj["test_command"]
    if (
        not isinstance(test_command, list)
        or not test_command
        or not all(isinstance(arg, str) and arg != "" for arg in test_command)
    ):
        raise ProjectError("[project].test_command must be a non-empty list of strings")

    raw_copy = proj.get("copy_untracked", [])
    if not isinstance(raw_copy, list) or not all(isinstance(x, str) for x in raw_copy):
        raise ProjectError("[project].copy_untracked must be a list of strings")
    copy_untracked = [
        validate_relative_path(entry, "copy_untracked entry", ProjectError)
        for entry in raw_copy
    ]

    raw_env = proj.get("env", {})
    if not isinstance(raw_env, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in raw_env.items()
    ):
        raise ProjectError("[project].env must be a table of strings")

    return Project(
        name=name,
        path=resolved_path,
        framework=framework,
        test_command=list(test_command),
        copy_untracked=copy_untracked,
        env=dict(raw_env),
    )
