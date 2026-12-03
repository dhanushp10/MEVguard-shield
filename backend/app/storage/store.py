"""Small SQLite document store (scenarios, pools, analyses, experiments)."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

KINDS = ("scenario", "pool", "analysis", "experiment")


class Store:
    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS documents (kind TEXT NOT NULL, id TEXT NOT NULL, created_at TEXT NOT NULL, "
            "body TEXT NOT NULL, PRIMARY KEY (kind, id))"
        )
        self._db.commit()

    def put(self, kind: str, doc_id: str, body_json: str) -> None:
        if kind not in KINDS:
            raise ValueError(f"unknown kind {kind!r}")
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO documents (kind, id, created_at, body) VALUES (?, ?, ?, ?)",
                             (kind, doc_id, now, body_json))
            self._db.commit()

    def get(self, kind: str, doc_id: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT body FROM documents WHERE kind = ? AND id = ?", (kind, doc_id)).fetchone()
        return json.loads(row[0]) if row else None

    def list(self, kind: str, limit: int = 1000) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT body FROM documents WHERE kind = ? ORDER BY created_at DESC, id LIMIT ?",
                                    (kind, limit)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def close(self) -> None:
        with self._lock:
            self._db.close()
