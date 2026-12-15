"""Internal shared helpers for Specful."""

from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path, PurePosixPath
import re
import signal
import subprocess
import time
import tomllib
from typing import Mapping


ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
METRIC_RE = re.compile(r"^SPECFUL_METRIC (\S+) (-?\d+(?:\.\d+)?)$")


def is_valid_id(value: object) -> bool:
    """Return True if value matches the standard identifier pattern."""
    return isinstance(value, str) and bool(ID_RE.match(value))


def utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO 8601 format ending with Z."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_toml_file(path: Path, error_cls: type[Exception]) -> dict:
    """Read and parse a TOML file, raising error_cls on missing or invalid input."""
    if not path.is_file():
        raise error_cls(f"Config file not found: {path}")
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise error_cls(f"Invalid TOML in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise error_cls(f"Invalid TOML root in {path}")
    return data


def validate_relative_path(raw: object, label: str, error_cls: type[Exception]) -> str:
    """Validate that raw is a non-empty relative path without '..' parts."""
    if not isinstance(raw, str) or not raw:
        raise error_cls(f"Invalid {label}: {raw!r}")
    if Path(raw).is_absolute() or PurePosixPath(raw).is_absolute() or raw.startswith("\\"):
        raise error_cls(f"{label} must be relative: {raw}")
    posix = PurePosixPath(raw)
    if ".." in posix.parts or ".." in Path(raw).parts:
        raise error_cls(f"{label} must not contain '..': {raw}")
    return posix.as_posix()


# Environment variables agents must never inherit: secrets Specful itself
# loaded (CogneeMemory records the ones Cognee pulls in from .env) and
# tool tokens agents never need.
AGENT_ENV_DENYLIST: set[str] = {"SNYK_TOKEN", "LLM_API_KEY", "EMBEDDING_API_KEY"}


def parse_metrics(output: str) -> dict[str, float]:
    """Extract SPECFUL_METRIC lines from command output (last value wins).

    A metric printed while Django's runner is mid-line lands after its
    "test (id) ... " prefix; the part after the last " ... " is read too.
    """
    metrics: dict[str, float] = {}
    for line in output.splitlines():
        line = line.rstrip("\r")
        candidates = [line]
        if " ... " in line:
            candidates.append(line.rsplit(" ... ", 1)[1])
        for candidate in candidates:
            match = METRIC_RE.match(candidate)
            if match:
                metrics[match.group(1)] = float(match.group(2))
                break
    return metrics


def run_process(
    cmd: list[str],
    cwd: Path,
    env: Mapping[str, str] | None = None,
    timeout: float | None = None,
) -> tuple[int | None, str, float, bool]:
    """Run a command without a shell, capturing merged stdout/stderr and handling timeouts."""
    start = time.monotonic()
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=dict(env) if env is not None else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
        start_new_session=True,
    )
    timed_out = False
    try:
        output, _ = proc.communicate(timeout=timeout)
        exit_code: int | None = proc.returncode
    except subprocess.TimeoutExpired:
        timed_out = True
        exit_code = None
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError:
            proc.kill()
        output, _ = proc.communicate()
    duration = time.monotonic() - start
    return exit_code, output or "", duration, timed_out
