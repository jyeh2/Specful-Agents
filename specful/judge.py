"""Judge an attempt: just as good (behaviour passes) and better (target passes)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path, PurePosixPath

from specful._utils import parse_metrics, utc_now_iso
from specful.agents import Attempt
from specful.errors import JudgeError, SpecfulError
from specful.graders import Grader
from specful.project import Project
from specful.validate import ValidationReport


@dataclass
class GridRow:
    test: str
    kind: str
    old: str
    new: str


@dataclass
class Verdict:
    attempt_id: str
    verdict: str
    reasons: list[str]
    grid: list[GridRow]
    metrics: dict[str, dict[str, float | None]]
    judged_at: str

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Verdict":
        return cls(
            attempt_id=data["attempt_id"],
            verdict=data["verdict"],
            reasons=list(data["reasons"]),
            grid=[GridRow(**row) for row in data["grid"]],
            metrics={k: dict(v) for k, v in data["metrics"].items()},
            judged_at=data["judged_at"],
        )


def _grid(grader: Grader, report: ValidationReport, new: dict[str, str] | None) -> list[GridRow]:
    rows = []
    for kind, tests in (("behaviour", grader.behaviour_tests), ("target", grader.target_tests)):
        for test in tests:
            rows.append(GridRow(
                test=test,
                kind=kind,
                old=report.results.get(test, "missing"),
                new=new[test] if new is not None else "not-run",
            ))
    return rows


def _metrics(old: dict[str, float], new: dict[str, float] | None) -> dict[str, dict[str, float | None]]:
    new = new or {}
    return {
        name: {"old": old.get(name), "new": new.get(name)}
        for name in sorted(set(old) | set(new))
    }


def _touched_dests(grader: Grader, attempt: Attempt) -> list[str]:
    changed = set(attempt.changed_paths)
    touched = []
    for f in grader.files:
        # An ignored file at a grader path never shows in changed_paths; catch it too.
        target = Path(attempt.sandbox_path) / PurePosixPath(f.dest)
        if f.dest in changed or target.exists() or target.is_symlink():
            touched.append(f.dest)
    return touched


def judge(project: Project, grader: Grader, attempt: Attempt,
          report: ValidationReport) -> Verdict:
    """Decide accepted / rejected / no-fix / invalid-grader, and save the verdict."""
    new_results: dict[str, str] | None = None
    new_metrics: dict[str, float] | None = None

    if not report.valid:
        verdict, reasons, grid = "invalid-grader", ["grader is not valid"], []
    elif not attempt.changed_paths:
        verdict, reasons = "no-fix", ["no changes"]
        grid = _grid(grader, report, None)
    elif touched := _touched_dests(grader, attempt):
        verdict = "rejected"
        reasons = [f"touched grader path: {dest}" for dest in touched]
        grid = _grid(grader, report, None)
    else:
        sandbox = Path(attempt.sandbox_path)
        if not sandbox.is_dir():
            raise JudgeError(f"sandbox is gone: {sandbox}")
        try:
            grader.install(sandbox)
            try:
                run = project.run_tests(grader.all_tests, cwd=sandbox)
            finally:
                grader.uninstall(sandbox)
        except SpecfulError as exc:
            raise JudgeError(f"could not run the grader: {exc}") from exc
        new_results = run.results
        new_metrics = parse_metrics(run.output)
        reasons = [
            f"changed behaviour: {t} is {new_results[t]}"
            for t in grader.behaviour_tests if new_results[t] != "pass"
        ] + [
            f"not better: {t} is {new_results[t]}"
            for t in grader.target_tests if new_results[t] != "pass"
        ]
        verdict = "rejected" if reasons else "accepted"
        grid = _grid(grader, report, new_results)

    result = Verdict(
        attempt_id=attempt.id,
        verdict=verdict,
        reasons=reasons,
        grid=grid,
        metrics=_metrics(report.metrics, new_metrics),
        judged_at=utc_now_iso(),
    )
    _save(result, Path(attempt.sandbox_path).parent.parent)
    return result


def _save(verdict: Verdict, work: Path) -> None:
    target = work / "verdicts" / f"{verdict.attempt_id}.json"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(verdict.to_dict(), indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, target)
    except OSError as exc:
        raise JudgeError(f"could not save verdict: {exc}") from exc
