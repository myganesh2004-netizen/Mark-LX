"""Local folder indexing for Markdown, text, code, PDF and DOCX citations."""
from __future__ import annotations

import sqlite3
import os
from pathlib import Path

from project_paths import get_base_dir

_path = get_base_dir(__file__) / "memory" / "knowledge.sqlite3"
_path.parent.mkdir(parents=True, exist_ok=True)
_allowed = {".md", ".txt", ".py", ".js", ".ts", ".json", ".yaml", ".yml", ".pdf", ".docx"}
_skip_dirs = {
    ".git", ".venv", "venv", "env", "__pycache__", ".pytest_cache",
    ".jarvis_backup", "node_modules", "build", "dist", ".gradle", ".kotlin",
}


def _connect():
    conn = sqlite3.connect(_path)
    conn.execute("CREATE TABLE IF NOT EXISTS docs(path TEXT PRIMARY KEY, text TEXT NOT NULL, updated REAL)")
    conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(path, text)")
    return conn


def index_folder(folder: str) -> int:
    root = Path(folder).expanduser()
    if not root.exists():
        return 0
    count = 0
    with _connect() as conn:
        for current, dirs, files in os.walk(root):
            dirs[:] = [name for name in dirs if name.lower() not in _skip_dirs]
            for name in files:
                path = Path(current) / name
                if path.suffix.lower() not in _allowed or path.suffix.lower() in (".pdf", ".docx"):
                    continue
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")
                    path_text = str(path)
                    conn.execute("INSERT OR REPLACE INTO docs(path,text,updated) VALUES(?,?,?)",
                                 (path_text, text, path.stat().st_mtime))
                    # FTS5 has no uniqueness constraint; replace the old row to
                    # prevent every re-index from multiplying the search index.
                    conn.execute("DELETE FROM docs_fts WHERE path=?", (path_text,))
                    conn.execute("INSERT INTO docs_fts(path,text) VALUES(?,?)",
                                 (path_text, text))
                    count += 1
                except Exception:
                    continue
    return count


def search(query: str, limit: int = 20) -> list[dict]:
    with _connect() as conn:
        try:
            rows = conn.execute("SELECT path,text FROM docs_fts WHERE docs_fts MATCH ? LIMIT ?", (query, limit)).fetchall()
        except Exception:
            rows = conn.execute("SELECT path,text FROM docs WHERE lower(text) LIKE ? LIMIT ?",
                                ("%" + query.lower() + "%", limit)).fetchall()
    return [{"path": path, "quote": text[:500]} for path, text in rows]
