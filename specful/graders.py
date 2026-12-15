"""Hidden grader store: per-problem test files, test lists and the agent prompt."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
import shutil

from specful._utils import is_valid_id, load_toml_file, validate_relative_path
from specful.errors import GraderError
from specful.project import Project


@dataclass
class GraderFile:
    """One hidden test file and where it goes in a checkout."""

    src: Path
    dest: str


@dataclass
class Grader:
    """A problem's hidden grader."""

    problem_id: str
    title: str
    base_commit: str
    files: list[GraderFile]
    behaviour_tests: list[str]
    target_tests: list[str]
    prompt: str
    problem_dir: Path | None = field(default=None, compare=False, repr=False)
    # checkout -> folders that install() created, deepest first.
    _created_dirs: dict[Path, list[Path]] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )

    @property
    def all_tests(self) -> list[str]:
        return list(self.behaviour_tests) + list(self.target_tests)

    def _dest_path(self, checkout: Path, dest: str) -> Path:
        target = checkout / PurePosixPath(dest)
        # A symlinked folder in the checkout must not send files elsewhere.
        try:
            target.parent.resolve().relative_to(checkout)
        except ValueError as exc:
            raise GraderError(f"grader path escapes the checkout: {dest}") from exc
        return target

    def install(self, checkout: Path) -> list[Path]:
        """Copy every grader file into the checkout; all or nothing."""
        checkout = Path(checkout).resolve()
        if not checkout.is_dir():
            raise GraderError(f"checkout does not exist: {checkout}")
        targets = [self._dest_path(checkout, f.dest) for f in self.files]
        for f, target in zip(self.files, targets):
            if target.exists() or target.is_symlink():
                raise GraderError(f"grader path already exists in checkout: {f.dest}")

        created: list[Path] = []
        installed: list[Path] = []
        try:
            for f, target in zip(self.files, targets):
                missing = []
                parent = target.parent
                while not parent.exists():
                    missing.append(parent)
                    parent = parent.parent
                for folder in reversed(missing):
                    folder.mkdir()
                    created.append(folder)
                shutil.copyfile(f.src, target)
                installed.append(target)
        except OSError as exc:
            for path in installed:
                path.unlink(missing_ok=True)
            _remove_empty_dirs(sorted(created, key=lambda p: len(p.parts), reverse=True))
            raise GraderError(f"could not install grader: {exc}") from exc

        self._created_dirs[checkout] = sorted(
            created, key=lambda p: len(p.parts), reverse=True
        )
        return installed

    def uninstall(self, checkout: Path) -> None:
        """Remove installed grader files and the empty folders install made."""
        checkout = Path(checkout).resolve()
        for f in self.files:
            target = checkout / PurePosixPath(f.dest)
            try:
                if target.is_symlink() or target.is_file():
                    target.unlink()
            except FileNotFoundError:
                pass
            except OSError as exc:
                raise GraderError(f"could not remove grader file {f.dest}: {exc}") from exc
        _remove_empty_dirs(self._created_dirs.pop(checkout, []))


def problem_folder(grader: Grader) -> Path:
    """The grader's folder in the store (where grader.toml lives)."""
    if grader.problem_dir is not None:
        return Path(grader.problem_dir)
    for f in grader.files:  # a hand-made Grader: src lies inside the folder
        for parent in f.src.parents:
            if parent.name == grader.problem_id and (parent / "grader.toml").is_file():
                return parent
    raise GraderError(f"cannot find the problem folder for {grader.problem_id}")


def _remove_empty_dirs(folders: list[Path]) -> None:
    for folder in folders:
        try:
            folder.rmdir()
        except OSError:
            pass


def leaked_strings(
    text: str,
    tests: list[str],
    files: list[GraderFile],
    include_full_ids: bool = False,
) -> list[str]:
    """Return grader strings found in text (case-sensitive), in check order."""
    found: list[str] = []

    def check(needle: str) -> None:
        if needle and needle in text and needle not in found:
            found.append(needle)

    for test in tests:
        check(test.rsplit(".", 1)[-1])
    if include_full_ids:
        for test in tests:
            check(test)
    for f in files:
        check(f.dest)
    for f in files:
        check(f.src.name)
    return found


class GraderStore:
    """Folder of hidden graders, kept apart from the project agents work on."""

    def __init__(self, root: str | Path, project: Project):
        root_path = Path(root).resolve()
        if not root_path.is_dir():
            raise GraderError(f"grader store does not exist: {root_path}")
        project_path = Path(project.path).resolve()
        if (
            root_path == project_path
            or root_path.is_relative_to(project_path)
            or project_path.is_relative_to(root_path)
        ):
            raise GraderError(
                "grader store and project overlap: graders must live outside the project"
            )
        self.root = root_path
        self.project = project

    def problem_ids(self) -> list[str]:
        ids = []
        for child in self.root.iterdir():
            if is_valid_id(child.name) and child.is_dir() and (child / "grader.toml").is_file():
                ids.append(child.name)
        return sorted(ids)

    def problem_dir(self, problem_id: str) -> Path:
        if not is_valid_id(problem_id):
            raise GraderError(f"invalid problem id: {problem_id!r}")
        folder = self.root / problem_id
        if not folder.is_dir() or not (folder / "grader.toml").is_file():
            raise GraderError(f"unknown problem: {problem_id}")
        return folder

    def load(self, problem_id: str) -> Grader:
        folder = self.problem_dir(problem_id)
        data = load_toml_file(folder / "grader.toml", GraderError)

        problem = data.get("problem")
        grader = data.get("grader")
        if not isinstance(problem, dict):
            raise GraderError("grader.toml: missing [problem]")
        if not isinstance(grader, dict):
            raise GraderError("grader.toml: missing [grader]")
        title = _required_str(problem, "title", "problem")
        base_commit = _required_str(problem, "base_commit", "problem")

        behaviour = _test_list(grader, "behaviour_tests")
        target = _test_list(grader, "target_tests")
        seen: set[str] = set()
        for test in behaviour + target:
            if test in seen:
                raise GraderError(f"test id listed twice: {test}")
            seen.add(test)

        raw_files = grader.get("files")
        if not isinstance(raw_files, list):
            raise GraderError("grader.toml: [grader].files must be a list")
        files: list[GraderFile] = []
        dests: set[str] = set()
        for entry in raw_files:
            if not isinstance(entry, dict):
                raise GraderError("grader.toml: each file needs src and dest")
            src_raw = entry.get("src")
            dest_raw = entry.get("dest")
            if not isinstance(src_raw, str) or not src_raw:
                raise GraderError("grader.toml: file src missing")
            src = (folder / src_raw).resolve()
            if not src.is_relative_to(folder.resolve()) or src == folder.resolve():
                raise GraderError(f"grader file is outside the problem folder: {src_raw}")
            if not src.is_file():
                raise GraderError(f"grader file not found: {src_raw}")
            dest = validate_relative_path(dest_raw, "grader dest", GraderError)
            if dest in dests:
                raise GraderError(f"two grader files share a dest: {dest}")
            dests.add(dest)
            files.append(GraderFile(src=src, dest=dest))

        prompt_path = folder / "prompt.md"
        if not prompt_path.is_file():
            raise GraderError(f"prompt.md missing for problem {problem_id}")
        try:
            prompt = prompt_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise GraderError(f"could not read prompt.md: {exc}") from exc

        leaks = leaked_strings(prompt, behaviour + target, files)
        if leaks:
            raise GraderError(
                "prompt.md leaks grader details: " + ", ".join(repr(x) for x in leaks)
            )

        return Grader(
            problem_id=problem_id,
            title=title,
            base_commit=base_commit,
            files=files,
            behaviour_tests=behaviour,
            target_tests=target,
            prompt=prompt,
            problem_dir=folder,
        )


def _required_str(table: dict, key: str, section: str) -> str:
    value = table.get(key)
    if not isinstance(value, str) or not value:
        raise GraderError(f"grader.toml: missing [{section}].{key}")
    return value


def _test_list(table: dict, key: str) -> list[str]:
    value = table.get(key)
    if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
        raise GraderError(f"grader.toml: [grader].{key} must be a list of test ids")
    if not value:
        raise GraderError(f"grader.toml: [grader].{key} is empty")
    return list(value)
