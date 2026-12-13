from __future__ import annotations

import sqlite3
from pathlib import Path


class TaskStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path)
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute(
            """CREATE TABLE IF NOT EXISTS tasks (
                message_id INTEGER PRIMARY KEY,
                text TEXT NOT NULL,
                deadline REAL NOT NULL,
                status TEXT NOT NULL,
                answer_message_id INTEGER,
                corrections INTEGER NOT NULL DEFAULT 0,
                summary TEXT
            )"""
        )
        self.connection.execute(
            "CREATE TABLE IF NOT EXISTS task_answers (answer_id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL)"
        )
        self.connection.execute("CREATE TABLE IF NOT EXISTS feedback (message_id INTEGER PRIMARY KEY)")
        self.connection.commit()

    def add(self, message_id: int, text: str, deadline: float) -> bool:
        cursor = self.connection.execute(
            "INSERT OR IGNORE INTO tasks(message_id,text,deadline,status) VALUES(?,?,?,'pending')",
            (message_id, text, deadline),
        )
        self.connection.commit()
        return cursor.rowcount == 1

    def status(self, message_id: int) -> str | None:
        row = self.connection.execute("SELECT status FROM tasks WHERE message_id=?", (message_id,)).fetchone()
        return row[0] if row else None

    def set_status(self, message_id: int, status: str, summary: str | None = None) -> None:
        self.connection.execute(
            "UPDATE tasks SET status=?, summary=COALESCE(?, summary) WHERE message_id=?",
            (status, summary, message_id),
        )
        self.connection.commit()

    def set_answer(self, message_id: int, answer_id: int) -> None:
        self.connection.execute("UPDATE tasks SET answer_message_id=? WHERE message_id=?", (answer_id, message_id))
        self.connection.execute(
            "INSERT OR IGNORE INTO task_answers(answer_id,task_id) VALUES(?,?)", (answer_id, message_id)
        )
        self.connection.commit()

    def task_for_answer(self, answer_id: int) -> int | None:
        row = self.connection.execute(
            "SELECT task_id FROM task_answers WHERE answer_id=?", (answer_id,)
        ).fetchone()
        return row[0] if row else None

    def has_answer(self, message_id: int) -> bool:
        row = self.connection.execute(
            "SELECT 1 FROM task_answers WHERE task_id=? LIMIT 1", (message_id,)
        ).fetchone()
        return row is not None

    def increment_corrections(self, message_id: int) -> int:
        self.connection.execute("UPDATE tasks SET corrections=corrections+1 WHERE message_id=?", (message_id,))
        self.connection.commit()
        return self.connection.execute(
            "SELECT corrections FROM tasks WHERE message_id=?", (message_id,)
        ).fetchone()[0]

    def mark_feedback(self, message_id: int) -> bool:
        cursor = self.connection.execute("INSERT OR IGNORE INTO feedback(message_id) VALUES(?)", (message_id,))
        self.connection.commit()
        return cursor.rowcount == 1

    def unexpired(self, now: float) -> list[tuple[int, str]]:
        return self.connection.execute(
            "SELECT message_id,text FROM tasks WHERE status='pending' AND deadline>? ORDER BY message_id",
            (now,),
        ).fetchall()

    def interrupted(self) -> list[tuple[int, str, str]]:
        return self.connection.execute(
            "SELECT message_id,text,status FROM tasks WHERE status IN ('sending','summarizing')"
        ).fetchall()

    def close(self) -> None:
        self.connection.close()
