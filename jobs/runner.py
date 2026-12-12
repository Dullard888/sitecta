from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from app.db import connect


class JobState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    RETRYING = "retrying"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class JobRecord:
    id: int
    state: JobState
    attempts: int
    max_attempts: int
    progress: int


class JobRepository:
    def create(self, job_type: str, entity_key: str = "", payload: dict[str, Any] | None = None, max_attempts: int = 3) -> int:
        con = connect()
        try:
            cur = con.execute(
                "INSERT INTO background_jobs(job_type,entity_key,payload_json,max_attempts) VALUES(?,?,?,?)",
                (job_type, entity_key, json.dumps(payload or {}, ensure_ascii=False), max(1, max_attempts)),
            )
            con.commit()
            return int(cur.lastrowid)
        finally:
            con.close()

    def start(self, job_id: int) -> None:
        self._update(job_id, "state='running',attempts=attempts+1,started_at=CURRENT_TIMESTAMP,error=NULL")

    def progress(self, job_id: int, value: int) -> None:
        con = connect()
        try:
            con.execute("UPDATE background_jobs SET progress=? WHERE id=?", (max(0, min(100, int(value))), int(job_id)))
            con.commit()
        finally:
            con.close()

    def complete(self, job_id: int) -> None:
        self._update(job_id, "state='completed',progress=100,finished_at=CURRENT_TIMESTAMP")

    def fail(self, job_id: int, error: str) -> JobState:
        con = connect()
        try:
            row = con.execute("SELECT attempts,max_attempts FROM background_jobs WHERE id=?", (int(job_id),)).fetchone()
            retry = bool(row and int(row["attempts"]) < int(row["max_attempts"]))
            state = JobState.RETRYING if retry else JobState.FAILED
            con.execute(
                "UPDATE background_jobs SET state=?,error=?,finished_at=CASE WHEN ?='failed' THEN CURRENT_TIMESTAMP ELSE NULL END WHERE id=?",
                (state.value, str(error)[:2000], state.value, int(job_id)),
            )
            con.commit()
            return state
        finally:
            con.close()

    def cancel(self, job_id: int) -> None:
        self._update(job_id, "state='cancelled',finished_at=CURRENT_TIMESTAMP")

    def list_recent(self, limit: int = 200) -> list[dict[str, Any]]:
        con = connect()
        try:
            return [dict(x) for x in con.execute(
                "SELECT * FROM background_jobs ORDER BY id DESC LIMIT ?", (int(limit),)
            ).fetchall()]
        finally:
            con.close()

    @staticmethod
    def _update(job_id: int, assignments: str) -> None:
        con = connect()
        try:
            con.execute(f"UPDATE background_jobs SET {assignments} WHERE id=?", (int(job_id),))
            con.commit()
        finally:
            con.close()
