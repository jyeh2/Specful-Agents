"""Isolated git-worktree sandboxes of the target project."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import tempfile
import threading

from specful._utils import is_valid_id
from specful.errors import SandboxError
from specful.project import Project


# Worktree add/remove write to the project's .git; one at a time.
_GIT_LOCK = threading.Lock()


def _git(cwd: Path, *args: str, env: dict[str, str] | None = None,
         check: bool = True) -> subprocess.CompletedProcess:
    run_env = dict(os.environ)
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        run_env.pop(key, None)
    if env:
        run_env.update(env)
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=cwd,
            env=run_env,
            capture_output=True,
            shell=False,
            check=False,
        )
    except OSError as exc:
        raise SandboxError(f"could not run git: {exc}") from exc
    if check and proc.returncode != 0:
        msg = proc.stderr.decode("utf-8", "replace").strip()
        raise SandboxError(f"git {args[0]} failed: {msg}")
    return proc


@dataclass
class Sandbox:
    """One fresh checkout of the project at base_commit."""

    name: str
    path: Path
    base_commit: str
    project: Project

    def _check_alive(self) -> None:
        if not (self.path / ".git").exists():
            raise SandboxError(f"sandbox does not exist: {self.path}")
        top = _git(self.path, "rev-parse", "--show-toplevel").stdout.decode().strip()
        if Path(top).resolve() != self.path:
            # Never let a broken sandbox fall through to the real repo.
            raise SandboxError(f"sandbox is not a git worktree: {self.path}")

    def _excludes(self) -> list[str]:
        return [f":(top,exclude,literal){p}" for p in self.project.copy_untracked]

    def _with_temp_index(self, *args: str) -> bytes:
        """Stage the whole tree into a throwaway index, then run git args."""
        self._check_alive()
        with tempfile.TemporaryDirectory(prefix="specful-index-") as tmp:
            env = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
            _git(self.path, "read-tree", self.base_commit, env=env)
            _git(self.path, "add", "-A", "--", ".", env=env)
            return _git(self.path, *args, env=env).stdout

    def changed_paths(self) -> list[str]:
        out = self._with_temp_index(
            "diff", "--cached", "--no-renames", "--name-only", "-z",
            self.base_commit, "--", ".", *self._excludes(),
        )
        paths = {p for p in out.decode("utf-8", "surrogateescape").split("\0") if p}
        return sorted(p for p in paths if not _under_any(p, self.project.copy_untracked))

    def diff(self) -> str:
        out = self._with_temp_index(
            "-c", "core.quotepath=off",
            "diff", "--cached", "--no-renames", "--no-color", "--no-ext-diff",
            "--binary", self.base_commit, "--", ".", *self._excludes(),
        )
        return out.decode("utf-8", "replace")

    def destroy(self) -> None:
        with _GIT_LOCK:
            _remove_worktree(self.project.path, self.path)


def _under_any(path: str, roots: list[str]) -> bool:
    p = PurePosixPath(path)
    return any(p == PurePosixPath(r) or PurePosixPath(r) in p.parents for r in roots)


def _remove_worktree(project_path: Path, path: Path) -> None:
    _git(project_path, "worktree", "remove", "--force", "--force", str(path), check=False)
    if path.exists() or path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    _git(project_path, "worktree", "prune", check=False)


def create_sandbox(project: Project, base_commit: str, work_dir: str | Path,
                   name: str) -> Sandbox:
    """Make work_dir/sandboxes/<name>: a detached worktree at base_commit."""
    if not is_valid_id(name):
        raise SandboxError(f"invalid sandbox name: {name!r}")
    project_path = Path(project.path).resolve()
    work = Path(work_dir).resolve()
    if work == project_path or work.is_relative_to(project_path):
        raise SandboxError("work folder must be outside the project")
    path = work / "sandboxes" / name
    if path.exists() or path.is_symlink():
        raise SandboxError(f"sandbox already exists: {name}")
    if not isinstance(base_commit, str) or not base_commit or base_commit.startswith("-"):
        raise SandboxError(f"not a commit: {base_commit!r}")
    proc = _git(project_path, "rev-parse", "--verify", "--quiet",
                f"{base_commit}^{{commit}}", check=False)
    if proc.returncode != 0:
        raise SandboxError(f"not a commit in the project: {base_commit}")
    full = proc.stdout.decode().strip()

    with _GIT_LOCK:
        if path.exists():
            raise SandboxError(f"sandbox already exists: {name}")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            _git(project_path, "worktree", "add", "--detach", "--quiet", str(path), full)
            sandbox = Sandbox(name=name, path=path.resolve(), base_commit=full,
                              project=project)
            sandbox._check_alive()
            for entry in project.copy_untracked:
                _copy_entry(project_path, sandbox.path, entry)
        except BaseException as exc:
            _remove_worktree(project_path, path)
            if isinstance(exc, SandboxError):
                raise
            if isinstance(exc, Exception):
                raise SandboxError(f"could not create sandbox {name}: {exc}") from exc
            raise
    return sandbox


def _copy_entry(project_path: Path, sandbox_path: Path, entry: str) -> None:
    src = project_path / PurePosixPath(entry)
    dest = sandbox_path / PurePosixPath(entry)
    if not (src.exists() or src.is_symlink()):
        raise SandboxError(f"copy_untracked entry not found: {entry}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir() and not src.is_symlink():
        shutil.copytree(src, dest, symlinks=True, dirs_exist_ok=True)
    else:
        shutil.copy2(src, dest, follow_symlinks=False)
