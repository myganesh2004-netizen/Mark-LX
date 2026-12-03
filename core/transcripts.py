"""Searchable local conversation transcript store."""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path
import sys

_base = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
_path = _base / "memory" / "transcripts.sqlite3"


def _connect():
    conn = sqlite3.connect(_path)
    conn.execute("CREATE TABLE IF NOT EXISTS turns(id INTEGER PRIMARY KEY, time REAL, role TEXT, text TEXT)")
    conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS turns_fts USING fts5(text)")
    return conn


def add(role: str, text: str) -> int:
    with _connect() as conn:
        cur = conn.execute("INSERT INTO turns(time,role,text) VALUES(?,?,?)", (time.time(), role, text))
        conn.execute("INSERT INTO turns_fts(rowid,text) VALUES(?,?)", (cur.lastrowid, text))
        return cur.lastrowid


def search(query: str, limit: int = 50) -> list[dict]:
    with _connect() as conn:
        try:
            rows = conn.execute("""SELECT t.id,t.time,t.role,t.text FROM turns_fts f JOIN turns t ON t.id=f.rowid
                                   WHERE turns_fts MATCH ? LIMIT ?""", (query, limit)).fetchall()
        except Exception:
            rows = conn.execute("SELECT id,time,role,text FROM turns WHERE lower(text) LIKE ? LIMIT ?",
                                ("%" + query.lower() + "%", limit)).fetchall()
    return [dict(zip(("id","time","role","text"), r)) for r in rows]
