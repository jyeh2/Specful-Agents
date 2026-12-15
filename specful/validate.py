"""Grader validation: on the old code, behaviour tests pass and target tests fail."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path

from specful._utils import is_valid_id, parse_metrics, utc_now_iso
from specful.errors import SpecfulError, ValidationError
from specful.graders import Grader
from specful.project import Project
from specful.sandbox import create_sandbox


@dataclass
class ValidationReport:
    problem_id: str
    base_commit: str
    valid: bool
    results: dict[str, str]
    reasons: list[str]
    metrics: dict[str, float]
    checked_at: str

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "ValidationReport":
        return cls(
            problem_id=data["problem_id"],
            base_commit=data["base_commit"],
            valid=bool(data["valid"]),
            results=dict(data["results"]),
            reasons=list(data["reasons"]),
            metrics={k: float(v) for k, v in data["metrics"].items()},
            checked_at=data["checked_at"],
        )


def _free_name(work: Path, prefix: str) -> str:
    n = 1
    while (work / "sandboxes" / f"{prefix}-{n}").exists():
        n += 1
    return f"{prefix}-{n}"


def judge_old_results(grader: Grader, results: dict[str, str]) -> list[str]:
    reasons = []
    for test in grader.behaviour_tests:
        if results[test] != "pass":
            reasons.append(f"behaviour test {test} is {results[test]} on old code (must pass)")
    for test in grader.target_tests:
        if results[test] != "fail":
            reasons.append(f"target test {test} is {results[test]} on old code (must fail)")
    return reasons


def validate(project: Project, grader: Grader, work_dir: str | Path) -> ValidationReport:
    """Run the grader on base_commit and save the report as validation.json."""
    work = Path(work_dir).resolve()
    name = _free_name(work, f"validate-{grader.problem_id}")
    try:
        sandbox = create_sandbox(project, grader.base_commit, work, name)
    except SpecfulError as exc:
        raise ValidationError(f"could not create sandbox: {exc}") from exc
    try:
        grader.install(sandbox.path)
        run = project.run_tests(grader.all_tests, cwd=sandbox.path)
    except SpecfulError as exc:
        raise ValidationError(f"validation run failed: {exc}") from exc
    finally:
        sandbox.destroy()

    results = {test: run.results[test] for test in grader.all_tests}
    reasons = judge_old_results(grader, results)
    report = ValidationReport(
        problem_id=grader.problem_id,
        base_commit=sandbox.base_commit,
        valid=not reasons,
        results=results,
        reasons=reasons,
        metrics=parse_metrics(run.output),
        checked_at=utc_now_iso(),
    )
    _save(report, grader)
    return report


def _report_path(graders_root: Path, problem_id: str) -> Path:
    return Path(graders_root).resolve() / problem_id / "validation.json"


def _save(report: ValidationReport, grader: Grader) -> None:
    target = _problem_dir(grader) / "validation.json"
    tmp = target.with_name("validation.json.tmp")
    try:
        tmp.write_text(json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, target)
    except OSError as exc:
        raise ValidationError(f"could not save validation report: {exc}") from exc


def _problem_dir(grader: Grader) -> Path:
    if grader.problem_dir is not None:
        return Path(grader.problem_dir)
    for f in grader.files:
        # A hand-made Grader: src lies inside the problem folder.
        for parent in f.src.parents:
            if parent.name == grader.problem_id and (parent / "grader.toml").is_file():
                return parent
    raise ValidationError(f"cannot find the problem folder for {grader.problem_id}")


def load_report(graders_root: Path, problem_id: str) -> ValidationReport | None:
    if not is_valid_id(problem_id):
        return None
    path = _report_path(graders_root, problem_id)
    if not path.is_file():
        return None
    try:
        return ValidationReport.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValidationError(f"could not read validation report: {exc}") from exc
