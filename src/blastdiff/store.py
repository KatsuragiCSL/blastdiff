"""SQLite WAL review session store strictly under .git/blastdiff/state.db."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from uuid import uuid4

from blastdiff.core.models import ReviewRound, ReviewThread, RoundDelta

MAX_STORED_OUTPUT_CHARS = 20_000
VALID_SEVERITIES = frozenset({"blocker", "suggestion", "question", "note"})
VALID_THREAD_STATUSES = frozenset({"open", "resolved", "outdated"})

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    branch TEXT NOT NULL,
    base_ref TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rounds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    round_number INTEGER NOT NULL,
    head_sha TEXT NOT NULL,
    diff_fingerprint TEXT NOT NULL,
    file_hashes TEXT NOT NULL,
    summary TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_rounds_session_num
    ON rounds (session_id, round_number);

CREATE TABLE IF NOT EXISTS threads (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    file_path TEXT NOT NULL,
    line INTEGER NOT NULL,
    symbol_name TEXT,
    hunk_fingerprint TEXT NOT NULL,
    severity TEXT NOT NULL,
    body TEXT NOT NULL,
    status TEXT NOT NULL,
    round_created INTEGER NOT NULL,
    round_resolved INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_threads_session_status
    ON threads (session_id, status);

CREATE TABLE IF NOT EXISTS verifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    command TEXT NOT NULL,
    passed INTEGER NOT NULL,
    output TEXT NOT NULL,
    coverage_source TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_verifications_session
    ON verifications (session_id, id);
"""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _row_to_round(row: sqlite3.Row) -> ReviewRound:
    try:
        raw_hashes = json.loads(row["file_hashes"])
        file_hashes = (
            {str(k): str(v) for k, v in raw_hashes.items()}
            if isinstance(raw_hashes, dict)
            else {}
        )
    except (json.JSONDecodeError, TypeError):
        file_hashes = {}
    return ReviewRound(
        round_number=int(row["round_number"]),
        created_at=str(row["created_at"]),
        head_sha=str(row["head_sha"]),
        diff_fingerprint=str(row["diff_fingerprint"]),
        file_hashes=file_hashes,
        summary=str(row["summary"]),
    )


def _row_to_thread(row: sqlite3.Row) -> ReviewThread:
    return ReviewThread(
        id=str(row["id"]),
        session_id=str(row["session_id"]),
        file_path=str(row["file_path"]),
        line=int(row["line"]),
        symbol_name=row["symbol_name"],
        hunk_fingerprint=str(row["hunk_fingerprint"] or ""),
        severity=row["severity"],
        body=str(row["body"]),
        status=row["status"],
        round_created=int(row["round_created"]),
        round_resolved=(
            int(row["round_resolved"])
            if row["round_resolved"] is not None
            else None
        ),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


class ReviewStore:
    """Single owner of persistent local review state inside .git/blastdiff/."""

    def __init__(self, git_dir: str | Path) -> None:
        self.store_dir = Path(git_dir) / "blastdiff"
        self.store_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.store_dir / "state.db"
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA busy_timeout=5000;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)

    def get_or_create_session(self, branch: str, base_ref: str) -> str:
        now = _utc_now()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT id FROM sessions
                WHERE branch = ? AND base_ref = ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (branch, base_ref),
            ).fetchone()
            if row is not None:
                session_id = str(row["id"])
                conn.execute(
                    "UPDATE sessions SET updated_at = ? WHERE id = ?",
                    (now, session_id),
                )
                return session_id

            session_id = f"ses_{uuid4().hex[:12]}"
            conn.execute(
                """
                INSERT INTO sessions (id, branch, base_ref, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (session_id, branch, base_ref, now, now),
            )
            return session_id

    def list_rounds(self, session_id: str) -> list[ReviewRound]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT round_number, created_at, head_sha, diff_fingerprint,
                       file_hashes, summary
                FROM rounds
                WHERE session_id = ?
                ORDER BY round_number ASC
                """,
                (session_id,),
            ).fetchall()
        return [_row_to_round(row) for row in rows]

    def record_round_if_changed(
        self,
        session_id: str,
        head_sha: str,
        diff_fingerprint: str,
        file_hashes: dict[str, str],
        summary: str = "",
    ) -> tuple[ReviewRound, bool]:
        now = _utc_now()
        serialized_hashes = json.dumps(file_hashes, sort_keys=True)
        with self._connect() as conn:
            latest = conn.execute(
                """
                SELECT round_number, created_at, head_sha, diff_fingerprint,
                       file_hashes, summary
                FROM rounds
                WHERE session_id = ?
                ORDER BY round_number DESC
                LIMIT 1
                """,
                (session_id,),
            ).fetchone()

            if latest is not None and str(latest["diff_fingerprint"]) == diff_fingerprint:
                return _row_to_round(latest), False

            next_round = int(latest["round_number"]) + 1 if latest is not None else 1
            conn.execute(
                """
                INSERT INTO rounds (
                    session_id, round_number, head_sha, diff_fingerprint,
                    file_hashes, summary, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    next_round,
                    head_sha,
                    diff_fingerprint,
                    serialized_hashes,
                    summary,
                    now,
                ),
            )
            conn.execute(
                "UPDATE sessions SET updated_at = ? WHERE id = ?",
                (now, session_id),
            )

        return (
            ReviewRound(
                round_number=next_round,
                created_at=now,
                head_sha=head_sha,
                diff_fingerprint=diff_fingerprint,
                file_hashes=dict(file_hashes),
                summary=summary,
            ),
            True,
        )

    def compute_delta(
        self,
        session_id: str,
        current_file_hashes: dict[str, str],
        from_round: int | None = None,
    ) -> RoundDelta | None:
        rounds = self.list_rounds(session_id)
        if not rounds:
            return None

        target: ReviewRound | None = None
        if from_round is not None:
            for item in rounds:
                if item.round_number == from_round:
                    target = item
                    break
            if target is None:
                return None
        else:
            if len(rounds) < 2:
                return None
            target = rounds[-2]

        prev_hashes = target.file_hashes
        prev_keys = set(prev_hashes.keys())
        curr_keys = set(current_file_hashes.keys())

        added_files = sorted(curr_keys - prev_keys)
        removed_files = sorted(prev_keys - curr_keys)
        common = prev_keys & curr_keys
        changed_files = sorted(
            path for path in common if prev_hashes[path] != current_file_hashes[path]
        )
        unchanged_files = sorted(
            path for path in common if prev_hashes[path] == current_file_hashes[path]
        )

        return RoundDelta(
            from_round=target.round_number,
            to_label="current",
            changed_files=changed_files,
            added_files=added_files,
            removed_files=removed_files,
            unchanged_files=unchanged_files,
        )

    def add_thread(
        self,
        session_id: str,
        file_path: str,
        line: int,
        body: str,
        severity: str = "blocker",
        symbol_name: str | None = None,
        hunk_fingerprint: str = "",
        round_created: int = 1,
    ) -> ReviewThread:
        if severity not in VALID_SEVERITIES:
            raise ValueError(
                f"Invalid thread severity '{severity}'. Expected one of {sorted(VALID_SEVERITIES)}."
            )
        clean_body = body.strip()
        if not clean_body:
            raise ValueError("Review thread body must not be empty.")

        now = _utc_now()
        thread_id = f"thr_{uuid4().hex[:10]}"
        norm_path = file_path.replace("\\", "/")
        while norm_path.startswith("./"):
            norm_path = norm_path[2:]
        norm_path = norm_path.lstrip("/")
        line_num = max(1, int(line))

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO threads (
                    id, session_id, file_path, line, symbol_name,
                    hunk_fingerprint, severity, body, status,
                    round_created, round_resolved, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    thread_id,
                    session_id,
                    norm_path,
                    line_num,
                    symbol_name,
                    hunk_fingerprint,
                    severity,
                    clean_body,
                    "open",
                    round_created,
                    None,
                    now,
                    now,
                ),
            )
            conn.execute(
                "UPDATE sessions SET updated_at = ? WHERE id = ?",
                (now, session_id),
            )

        return ReviewThread(
            id=thread_id,
            session_id=session_id,
            file_path=norm_path,
            line=line_num,
            symbol_name=symbol_name,
            hunk_fingerprint=hunk_fingerprint,
            severity=severity,  # type: ignore[arg-type]
            body=clean_body,
            status="open",
            round_created=round_created,
            round_resolved=None,
            created_at=now,
            updated_at=now,
        )

    def get_thread(self, thread_id: str) -> ReviewThread | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM threads WHERE id = ?", (thread_id,)
            ).fetchone()
        return _row_to_thread(row) if row is not None else None

    def list_threads(
        self, session_id: str, status: str | None = None
    ) -> list[ReviewThread]:
        with self._connect() as conn:
            if status is not None:
                rows = conn.execute(
                    """
                    SELECT * FROM threads
                    WHERE session_id = ? AND status = ?
                    ORDER BY created_at ASC
                    """,
                    (session_id, status),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM threads
                    WHERE session_id = ?
                    ORDER BY created_at ASC
                    """,
                    (session_id,),
                ).fetchall()
        return [_row_to_thread(row) for row in rows]

    def update_thread_status(
        self,
        thread_id: str,
        status: str,
        round_resolved: int | None = None,
    ) -> ReviewThread | None:
        if status not in VALID_THREAD_STATUSES:
            raise ValueError(
                f"Invalid thread status '{status}'. Expected one of {sorted(VALID_THREAD_STATUSES)}."
            )
        now = _utc_now()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM threads WHERE id = ?", (thread_id,)
            ).fetchone()
            if existing is None:
                return None

            resolved_val = None if status == "open" else round_resolved
            conn.execute(
                """
                UPDATE threads
                SET status = ?, round_resolved = ?, updated_at = ?
                WHERE id = ?
                """,
                (status, resolved_val, now, thread_id),
            )
            updated = conn.execute(
                "SELECT * FROM threads WHERE id = ?", (thread_id,)
            ).fetchone()
        return _row_to_thread(updated) if updated is not None else None

    def delete_thread(self, thread_id: str) -> bool:
        with self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM threads WHERE id = ?", (thread_id,)
            )
            return cursor.rowcount > 0

    def record_verification(
        self,
        session_id: str,
        command: str,
        passed: bool,
        output: str,
        coverage_source: str | None = None,
    ) -> None:
        now = _utc_now()
        trimmed_output = (
            output[-MAX_STORED_OUTPUT_CHARS:]
            if len(output) > MAX_STORED_OUTPUT_CHARS
            else output
        )
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO verifications (
                    session_id, command, passed, output, coverage_source, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    command,
                    1 if passed else 0,
                    trimmed_output,
                    coverage_source,
                    now,
                ),
            )
            conn.execute(
                "UPDATE sessions SET updated_at = ? WHERE id = ?",
                (now, session_id),
            )

    def get_latest_verification(self, session_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT command, passed, output, coverage_source, created_at
                FROM verifications
                WHERE session_id = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (session_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "command": str(row["command"]),
            "passed": bool(row["passed"]),
            "output": str(row["output"]),
            "coverage_source": row["coverage_source"],
            "created_at": str(row["created_at"]),
        }
