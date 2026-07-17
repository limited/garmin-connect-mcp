from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS cache (
    kind TEXT NOT NULL,
    cache_key TEXT NOT NULL,
    payload TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (kind, cache_key)
);

CREATE TABLE IF NOT EXISTS activities (
    activity_id TEXT PRIMARY KEY,
    start_time TEXT,
    activity_type TEXT,
    name TEXT,
    payload TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_activities_start_time
ON activities(start_time DESC);

CREATE TABLE IF NOT EXISTS sync_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    days INTEGER NOT NULL,
    status TEXT NOT NULL,
    details TEXT
);
"""


class Database:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.initialize()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def initialize(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA)

    @staticmethod
    def now() -> str:
        return datetime.now(UTC).isoformat()

    def put_cache(self, kind: str, cache_key: str, payload: Any) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO cache(kind, cache_key, payload, fetched_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(kind, cache_key) DO UPDATE SET
                    payload=excluded.payload,
                    fetched_at=excluded.fetched_at
                """,
                (kind, cache_key, json.dumps(payload, default=str), self.now()),
            )

    def get_cache(self, kind: str, cache_key: str) -> dict[str, Any] | list[Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT payload FROM cache WHERE kind=? AND cache_key=?",
                (kind, cache_key),
            ).fetchone()
        return json.loads(row["payload"]) if row else None

    def get_cache_record(self, kind: str, cache_key: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT payload, fetched_at FROM cache WHERE kind=? AND cache_key=?",
                (kind, cache_key),
            ).fetchone()
        if not row:
            return None
        return {"payload": json.loads(row["payload"]), "fetched_at": row["fetched_at"]}

    def list_cache(self, kind: str, start_key: str, end_key: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT cache_key, payload, fetched_at FROM cache
                WHERE kind=? AND cache_key BETWEEN ? AND ?
                ORDER BY cache_key ASC
                """,
                (kind, start_key, end_key),
            ).fetchall()
        return [
            {
                "key": row["cache_key"],
                "payload": json.loads(row["payload"]),
                "fetched_at": row["fetched_at"],
            }
            for row in rows
        ]

    def upsert_activities(self, activities: list[dict[str, Any]]) -> int:
        rows: list[tuple[str, str | None, str | None, str | None, str, str]] = []
        now = self.now()
        for item in activities:
            activity_id = item.get("activityId") or item.get("activity_id")
            if activity_id is None:
                continue
            type_value = item.get("activityType") or item.get("activity_type")
            if isinstance(type_value, dict):
                type_value = type_value.get("typeKey") or type_value.get("typeId")
            rows.append(
                (
                    str(activity_id),
                    item.get("startTimeLocal") or item.get("startTimeGMT"),
                    str(type_value) if type_value is not None else None,
                    item.get("activityName") or item.get("name"),
                    json.dumps(item, default=str),
                    now,
                )
            )
        if not rows:
            return 0
        with self.connect() as conn:
            conn.executemany(
                """
                INSERT INTO activities(
                    activity_id, start_time, activity_type, name, payload, fetched_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(activity_id) DO UPDATE SET
                    start_time=excluded.start_time,
                    activity_type=excluded.activity_type,
                    name=excluded.name,
                    payload=excluded.payload,
                    fetched_at=excluded.fetched_at
                """,
                rows,
            )
        return len(rows)

    def list_activities(
        self,
        start_date: str,
        end_date: str,
        activity_type: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        query = """
            SELECT payload FROM activities
            WHERE substr(start_time, 1, 10) BETWEEN ? AND ?
        """
        params: list[Any] = [start_date, end_date]
        if activity_type:
            query += " AND lower(activity_type)=lower(?)"
            params.append(activity_type)
        query += " ORDER BY start_time DESC LIMIT ?"
        params.append(limit)
        with self.connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [json.loads(row["payload"]) for row in rows]

    def get_activity(self, activity_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT payload FROM activities WHERE activity_id=?", (activity_id,)
            ).fetchone()
        return json.loads(row["payload"]) if row else None

    def start_sync(self, days: int) -> int:
        with self.connect() as conn:
            cursor = conn.execute(
                "INSERT INTO sync_runs(started_at, days, status) VALUES (?, ?, 'running')",
                (self.now(), days),
            )
            return int(cursor.lastrowid)

    def finish_sync(self, run_id: int, status: str, details: dict[str, Any]) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE sync_runs SET completed_at=?, status=?, details=? WHERE id=?
                """,
                (self.now(), status, json.dumps(details, default=str), run_id),
            )

    def latest_sync(self) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM sync_runs ORDER BY id DESC LIMIT 1").fetchone()
        if not row:
            return None
        result = dict(row)
        result["details"] = json.loads(result["details"]) if result["details"] else None
        return result
