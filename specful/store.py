"""SQLite results database: validation reports, attempts and verdicts."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3

from specful.errors import StoreError

_SCHEMA = """
CREATE TABLE IF NOT EXISTS reports (
    problem_id TEXT PRIMARY KEY,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS attempts (
    id TEXT PRIMARY KEY,
    problem_id TEXT NOT NULL,
    started_at TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS verdicts (
    attempt_id TEXT PRIMARY KEY,
    data TEXT NOT NULL
);
"""


class ResultsStore:
    """Every validation, attempt and verdict, keyed by id; saving replaces."""

    def __init__(self, db_path: str | Path, readonly: bool = False):
        self.db_path = Path(db_path).resolve()
        self.readonly = readonly
        self._conn: sqlite3.Connection | None = None
        try:
            if readonly:
                if self.db_path.is_file():
                    uri = self.db_path.as_uri() + "?mode=ro"
                    self._conn = sqlite3.connect(uri, uri=True)
            else:
                self.db_path.parent.mkdir(parents=True, exist_ok=True)
                self._conn = sqlite3.connect(self.db_path)
                with self._conn:
                    self._conn.executescript(_SCHEMA)
        except (sqlite3.Error, OSError) as exc:
            raise StoreError(f"could not open results database {self.db_path}: {exc}") from exc

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def _write(self, sql: str, params: tuple) -> None:
        if self._conn is None or self.readonly:
            raise StoreError("results database is read-only")
        try:
            with self._conn:
                self._conn.execute(sql, params)
        except sqlite3.Error as exc:
            raise StoreError(f"could not save to results database: {exc}") from exc

    def _read(self, sql: str, params: tuple) -> list[tuple]:
        if self._conn is None:
            return []
        try:
            return self._conn.execute(sql, params).fetchall()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):
                return []
            raise StoreError(f"could not read results database: {exc}") from exc
        except sqlite3.Error as exc:
            raise StoreError(f"could not read results database: {exc}") from exc

    def save_report(self, report) -> None:
        self._write(
            "INSERT OR REPLACE INTO reports (problem_id, data) VALUES (?, ?)",
            (report.problem_id, json.dumps(report.to_dict())),
        )

    def save_attempt(self, attempt) -> None:
        self._write(
            "INSERT OR REPLACE INTO attempts (id, problem_id, started_at, data)"
            " VALUES (?, ?, ?, ?)",
            (attempt.id, attempt.problem_id, attempt.started_at,
             json.dumps(attempt.to_dict())),
        )

    def save_verdict(self, verdict) -> None:
        self._write(
            "INSERT OR REPLACE INTO verdicts (attempt_id, data) VALUES (?, ?)",
            (verdict.attempt_id, json.dumps(verdict.to_dict())),
        )

    def get_report(self, problem_id: str) -> dict | None:
        rows = self._read("SELECT data FROM reports WHERE problem_id = ?", (problem_id,))
        return json.loads(rows[0][0]) if rows else None

    def _verdict(self, attempt_id: str) -> dict | None:
        rows = self._read("SELECT data FROM verdicts WHERE attempt_id = ?", (attempt_id,))
        return json.loads(rows[0][0]) if rows else None

    def get_attempt(self, attempt_id: str) -> dict | None:
        rows = self._read("SELECT data FROM attempts WHERE id = ?", (attempt_id,))
        if not rows:
            return None
        data = json.loads(rows[0][0])
        data["verdict"] = self._verdict(attempt_id)
        return data

    def list_attempts(self, problem_id: str) -> list[dict]:
        rows = self._read(
            "SELECT id, data FROM attempts WHERE problem_id = ? ORDER BY started_at, id",
            (problem_id,),
        )
        result = []
        for attempt_id, raw in rows:
            data = json.loads(raw)
            data["verdict"] = self._verdict(attempt_id)
            result.append(data)
        return result
