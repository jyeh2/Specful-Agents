"""Command line: python -m specful <command> [--config specful.toml]."""

from __future__ import annotations

import argparse
from functools import cached_property
import json
from pathlib import Path
import re
import sys
from typing import TYPE_CHECKING

from specful._utils import is_valid_id
from specful.agents import load_agents, run_attempts
from specful.config import load_memory_root, load_paths
from specful.errors import SpecfulError, SpecfulMemoryError
from specful.graders import GraderStore
from specful.judge import judge
from specful.memory import (
    KINDS, build_prompt, check_leaks, dataset_name, load_hints, recall_lessons,
    remember_file, remember_verdict,
)
from specful.project import load_project
from specful.store import ResultsStore
from specful.validate import ValidationReport, validate

if TYPE_CHECKING:  # pragma: no cover
    from specful.memory import Memory


_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


class UsageError(SpecfulError):
    """Bad command-line arguments."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # type: ignore[override]
        raise UsageError(message)


def clean(value: object) -> str:
    """Make agent-controlled text safe to print: control characters become '?'."""
    return _CONTROL_RE.sub("?", str(value))


def fmt_number(value: float | None) -> str:
    if value is None:
        return "-"
    if float(value).is_integer():
        return str(int(value))
    return str(value)


class Context:
    """Lazily loaded project, grader store and results database."""

    def __init__(self, config: str, memory: "Memory | None"):
        self.config = Path(config)
        self._memory = memory
        self._stores: list[ResultsStore] = []

    @cached_property
    def project(self):
        return load_project(self.config)

    @cached_property
    def paths(self) -> tuple[Path, Path]:
        return load_paths(self.config)

    @property
    def work(self) -> Path:
        return self.paths[1]

    @cached_property
    def graders(self) -> GraderStore:
        return GraderStore(self.paths[0], self.project)

    def results(self, readonly: bool = False) -> ResultsStore:
        store = ResultsStore(self.work / "specful.db", readonly=readonly)
        self._stores.append(store)
        return store

    def close(self) -> None:
        for store in self._stores:
            store.close()

    @property
    def memory(self) -> "Memory":
        if self._memory is None:
            from specful.memory import CogneeMemory

            self._memory = CogneeMemory(load_memory_root(self.config))
        return self._memory


def _out(line: str = "") -> None:
    sys.stdout.write(line + "\n")


def _json(document: object) -> None:
    sys.stdout.write(json.dumps(document, indent=2) + "\n")


def _problem_id(value: str) -> str:
    if not is_valid_id(value):
        raise UsageError(f"malformed problem id: {value!r}")
    return value


def _attempt_id(value: str) -> str:
    if not is_valid_id(value):
        raise UsageError(f"malformed attempt id: {value!r}")
    return value


def _status(report: dict | None) -> str:
    if report is None:
        return "not-validated"
    return "valid" if report.get("valid") else "invalid"


# --- commands ---------------------------------------------------------------

def cmd_problems(ctx: Context, args) -> int:
    results = ctx.results(readonly=True)
    rows = []
    for pid in ctx.graders.problem_ids():
        try:
            title = ctx.graders.load(pid).title
        except SpecfulError as exc:
            title = f"(cannot load grader: {exc})"
        rows.append({"id": pid, "title": title, "status": _status(results.get_report(pid))})
    if args.json:
        _json(rows)
    else:
        for row in rows:
            _out(clean(f"{row['id']}  {row['status']}  {row['title']}"))
    return 0


def cmd_validate(ctx: Context, args) -> int:
    grader = ctx.graders.load(_problem_id(args.problem))
    report = validate(ctx.project, grader, ctx.work)
    ctx.results().save_report(report)
    if report.valid:
        _out("valid")
        return 0
    _out("invalid")
    for reason in report.reasons:
        _out(f"  - {clean(reason)}")
    return 1


def _pick_agents(ctx: Context, names: str):
    configured = load_agents(ctx.config)
    picked = []
    for name in [n.strip() for n in names.split(",") if n.strip()]:
        if name not in configured:
            raise UsageError(f"unknown agent: {name}")
        picked.append(configured[name])
    if not picked:
        raise UsageError("no agents given")
    return picked


def cmd_run(ctx: Context, args) -> int:
    pid = _problem_id(args.problem)
    grader = ctx.graders.load(pid)
    results = ctx.results()
    saved = results.get_report(pid)
    if saved is None:
        raise UsageError("validate first")
    report = ValidationReport.from_dict(saved)
    agents = _pick_agents(ctx, args.agents)

    load_hints(grader)  # a bad hint stops the run before any agent starts
    memory = ctx.memory
    lessons = recall_lessons(memory, ctx.project, grader)
    prompt = build_prompt(grader, lessons)
    _out(f"lessons recalled: {len(lessons)}")
    sys.stdout.flush()

    attempts = run_attempts(ctx.project, grader, agents, ctx.work, prompt=prompt)
    for attempt in attempts:
        verdict = judge(ctx.project, grader, attempt, report)
        results.save_attempt(attempt)
        results.save_verdict(verdict)
        remember_verdict(memory, ctx.project, grader, attempt, verdict)
        _out(clean(f"{attempt.id} {attempt.status} {verdict.verdict}"))
    return 0


def _counts(verdict: dict | None, kind: str) -> str:
    if not verdict:
        return "-"
    rows = [r for r in verdict.get("grid", []) if r["kind"] == kind]
    if not rows or all(r["new"] == "not-run" for r in rows):
        return "-"
    return f"{sum(r['new'] == 'pass' for r in rows)}/{len(rows)}"


def _table(rows: list[list[str]]) -> list[str]:
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    return ["  ".join(cell.ljust(w) for cell, w in zip(row, widths)).rstrip() for row in rows]


def cmd_report(ctx: Context, args) -> int:
    pid = _problem_id(args.problem)
    grader = ctx.graders.load(pid)
    results = ctx.results(readonly=True)
    report = results.get_report(pid)
    attempts = results.list_attempts(pid)
    if args.json:
        _json({
            "problem": {"id": pid, "title": grader.title, "validation": report},
            "attempts": attempts,
        })
        return 0
    _out(clean(f"{pid}: {grader.title}"))
    _out(f"grader: {_status(report)}")
    if report is not None and not report.get("valid"):
        for reason in report.get("reasons", []):
            _out(f"  - {clean(reason)}")
    _out()
    if not attempts:
        _out("no attempts")
        return 0
    rows = [["ATTEMPT", "AGENT", "STATUS", "VERDICT", "BEHAVIOUR", "TARGET"]]
    for a in attempts:
        v = a.get("verdict")
        rows.append([clean(x) for x in (
            a["id"], a["agent"], a["status"], v["verdict"] if v else "-",
            _counts(v, "behaviour"), _counts(v, "target"),
        )])
    for line in _table(rows):
        _out(line)
    return 0


def cmd_show(ctx: Context, args) -> int:
    aid = _attempt_id(args.attempt)
    attempt = ctx.results(readonly=True).get_attempt(aid)
    if attempt is None:
        raise UsageError(f"unknown attempt: {aid}")
    if args.diff:
        sys.stdout.write(attempt["diff"])
        return 0
    if args.transcript:
        sys.stdout.write(_read_text(Path(attempt["transcript_path"]), "transcript"))
        return 0
    if args.prompt:
        sys.stdout.write(_read_text(ctx.work / "prompts" / f"{aid}.md", "prompt"))
        return 0
    if args.json:
        _json(attempt)
        return 0

    verdict = attempt.get("verdict")
    _out(f"attempt: {clean(attempt['id'])}")
    _out(f"agent: {clean(attempt['agent'])}")
    _out(f"status: {clean(attempt['status'])}")
    _out(f"duration: {float(attempt['duration_seconds']):.1f}s")
    _out(f"verdict: {clean(verdict['verdict']) if verdict else '-'}")
    if verdict:
        for reason in verdict.get("reasons", []):
            _out(f"  - {clean(reason)}")
        if verdict.get("grid"):
            _out("tests:")
            for row in verdict["grid"]:
                _out(clean(f"  {row['old']} -> {row['new']}  {row['kind']}  {row['test']}"))
        if verdict.get("metrics"):
            _out("metrics:")
            for name in sorted(verdict["metrics"]):
                m = verdict["metrics"][name]
                _out(clean(f"  {name}: {fmt_number(m.get('old'))} -> {fmt_number(m.get('new'))}"))
    return 0


_REMEMBER_KINDS = {"notes": "notes", "note": "notes",
                   "checkpoint": "checkpoints", "checkpoints": "checkpoints"}


def cmd_remember(ctx: Context, args) -> int:
    kind = _REMEMBER_KINDS.get(args.kind)
    if kind is None:
        raise UsageError(f"remember takes notes or checkpoint, not {args.kind!r}")
    path = Path(args.file)
    remember_file(ctx.memory, ctx.project, kind, path)
    _out(clean(f"remembered {kind}: {path.name}"))
    return 0


def cmd_ask(ctx: Context, args) -> int:
    datasets = [dataset_name(ctx.project, kind) for kind in KINDS]
    answers = [a for a in ctx.memory.recall(args.question, datasets) if isinstance(a, str)]
    if args.json:
        _json(answers)
    elif not answers:
        _out("no memories")
    else:
        _out("\n\n".join(clean(a) for a in answers))
    return 0


def cmd_feedback(ctx: Context, args) -> int:
    aid = _attempt_id(args.attempt)
    attempt = ctx.results(readonly=True).get_attempt(aid)
    if attempt is None:
        raise UsageError(f"unknown attempt: {aid}")
    grader = ctx.graders.load(attempt["problem_id"])
    leaks = check_leaks(grader, args.note)
    if leaks:
        raise SpecfulMemoryError(
            "feedback names hidden grader details: " + ", ".join(repr(x) for x in leaks)
        )
    text = (
        f"[specful feedback] problem: {attempt['problem_id']}\n"
        f"attempt: {aid} (agent {attempt['agent']})\n"
        f"{args.note}"
    )
    ctx.memory.improve(text, dataset_name(ctx.project, "verdicts"))
    _out("feedback saved")
    return 0


def cmd_forget(ctx: Context, args) -> int:
    dataset = dataset_name(ctx.project, args.kind)
    if not args.yes:
        raise UsageError(f"add --yes to forget {dataset}")
    ctx.memory.forget(dataset)
    _out(clean(f"forgot {dataset}"))
    return 0


def cmd_graph(ctx: Context, args) -> int:
    dataset = dataset_name(ctx.project, args.kind)
    out = Path(args.out) if args.out else ctx.work / f"graph-{args.kind}.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    if not ctx.memory.visualize(dataset, out):
        _out(clean(f"{dataset} is empty: nothing to draw"))
        return 1
    _out(clean(str(out)))
    return 0


def _read_text(path: Path, what: str) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise UsageError(f"cannot read {what}: {exc}") from exc


# --- parser -----------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    common = _Parser(add_help=False)
    common.add_argument("--config", default=argparse.SUPPRESS,
                        help="config file (default: specful.toml)")

    parser = _Parser(prog="specful", parents=[common],
                     description="Hand maintenance work to coding agents and check their fixes.")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)

    p = sub.add_parser("problems", parents=[common], help="list problems and grader status")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_problems)

    p = sub.add_parser("validate", parents=[common], help="check a grader on the old code")
    p.add_argument("problem")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("run", parents=[common], help="run agents on a problem and judge them")
    p.add_argument("problem")
    p.add_argument("--agents", required=True, help="comma-separated agent names")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("report", parents=[common], help="compare the agents' attempts")
    p.add_argument("problem")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("show", parents=[common], help="show one attempt")
    p.add_argument("attempt")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--json", action="store_true")
    group.add_argument("--diff", action="store_true")
    group.add_argument("--transcript", action="store_true")
    group.add_argument("--prompt", action="store_true")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("remember", parents=[common],
                       help="load an incident note or an Entire checkpoint excerpt into memory")
    p.add_argument("kind", help="notes or checkpoint")
    p.add_argument("file")
    p.set_defaults(func=cmd_remember)

    p = sub.add_parser("ask", parents=[common], help="ask the memory a question")
    p.add_argument("question")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_ask)

    p = sub.add_parser("feedback", parents=[common], help="correct or add to a verdict's lesson")
    p.add_argument("attempt")
    p.add_argument("note")
    p.set_defaults(func=cmd_feedback)

    p = sub.add_parser("graph", parents=[common], help="draw a memory dataset's knowledge graph (HTML)")
    p.add_argument("kind", nargs="?", default="verdicts", help="verdicts, notes or checkpoints")
    p.add_argument("--out", help="output file (default: <work>/graph-<kind>.html)")
    p.set_defaults(func=cmd_graph)

    p = sub.add_parser("forget", parents=[common], help="clear one memory dataset")
    p.add_argument("kind", help="verdicts, notes or checkpoints")
    p.add_argument("--yes", action="store_true")
    p.set_defaults(func=cmd_forget)

    return parser


def main(argv: list[str] | None = None, memory: "Memory | None" = None) -> int:
    """Run one command; returns the exit code. `memory` is for tests."""
    parser = build_parser()
    ctx = None
    try:
        args = parser.parse_args(argv)
        ctx = Context(getattr(args, "config", "specful.toml"), memory)
        return args.func(ctx, args)
    except (SpecfulError, OSError) as exc:
        sys.stderr.write(f"error: {clean(exc)}\n")
        return 2
    except SystemExit as exc:  # --help
        return exc.code if isinstance(exc.code, int) else 0
    finally:
        if ctx is not None:
            ctx.close()
