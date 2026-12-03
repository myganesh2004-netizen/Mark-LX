"""SQLite semantic-memory facade with lexical FTS fallback."""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
import sys

_base = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
_path = _base / "memory" / "memory.sqlite3"
_path.parent.mkdir(parents=True, exist_ok=True)


def _connect():
    conn = sqlite3.connect(_path)
    conn.execute("""CREATE TABLE IF NOT EXISTS memory (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        text TEXT NOT NULL,
        category TEXT DEFAULT 'general',
        confidence REAL DEFAULT 1.0,
        source TEXT DEFAULT '',
        created_at REAL,
        expires_at REAL
    )""")
    conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(text, content='memory', content_rowid='id')")
    return conn


def remember(text: str, category: str = "general", source: str = "", expires_at: float | None = None, confidence: float = 1.0) -> int:
    with _connect() as conn:
        cur = conn.execute(
            "INSERT INTO memory(text, category, confidence, source, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?)",
            (text.strip(), category, confidence, source, time.time(), expires_at),
        )
        rowid = cur.lastrowid
        conn.execute("INSERT INTO memory_fts(rowid, text) VALUES (?, ?)", (rowid, text.strip()))
        return rowid


def forget(query: str) -> int:
    with _connect() as conn:
        rows = conn.execute("SELECT id FROM memory WHERE lower(text) LIKE ?", ("%" + query.lower() + "%",)).fetchall()
        if not rows:
            return 0
        ids = [r[0] for r in rows]
        conn.execute("DELETE FROM memory WHERE id IN (%s)" % ",".join("?" for _ in ids), ids)
        conn.execute("DELETE FROM memory_fts WHERE rowid IN (%s)" % ",".join("?" for _ in ids), ids)
        return len(rows)


def search(query: str, limit: int = 20) -> list[dict]:
    now = time.time()
    with _connect() as conn:
        try:
            rows = conn.execute(
                """SELECT m.id,m.text,m.category,m.confidence,m.source,m.created_at,m.expires_at
                   FROM memory_fts f JOIN memory m ON m.id=f.rowid
                   WHERE memory_fts MATCH ? AND (m.expires_at IS NULL OR m.expires_at > ?)
                   LIMIT ?""",
                (query, now, limit),
            ).fetchall()
        except Exception:
            rows = conn.execute(
                """SELECT id,text,category,confidence,source,created_at,expires_at FROM memory
                   WHERE lower(text) LIKE ? AND (expires_at IS NULL OR expires_at > ?) LIMIT ?""",
                ("%" + query.lower() + "%", now, limit),
            ).fetchall()
    return [dict(zip(("id","text","category","confidence","source","created_at","expires_at"), r)) for r in rows]
