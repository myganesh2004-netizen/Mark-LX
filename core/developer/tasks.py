"""Project-local task checklist extracted from a saved implementation plan."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

STATUSES = {"todo", "in_progress", "review", "done", "blocked"}
_TASK = re.compile(r"^\s{0,3}(?:[-*+]\s+|\d+[.)]\s+)(?:\[([ xX])\]\s*)?(.+?)\s*$")
_FILES = re.compile(r"(?:files?\s*(?:touched)?\s*:\s*)(.+?)(?=(?:\s+[A-Z][\w /-]*\s*:)|$)", re.I)


def parse_tasks(content: str) -> list[dict]:
    """Parse top-level Markdown list tasks only inside Implementation Plan."""
    in_plan = False
    tasks = []
    for line in str(content or "").splitlines():
        heading = re.match(r"^\s{0,3}#{1,6}\s+(.+?)\s*$", line)
        if heading:
            title = heading.group(1).strip().lower()
            if title == "implementation plan":
                in_plan = True
                continue
            if in_plan and re.match(r"^#{1,2}\s", line):
                break
        if not in_plan:
            continue
        match = _TASK.match(line)
        if not match:
            continue
        checked, raw = match.groups()
        text = raw.strip()
        files_match = _FILES.search(text)
        files = []
        if files_match:
            files = [value.strip().strip("`* ").rstrip(".,;") for value in
                     re.split(r"[,;]", files_match.group(1)) if value.strip()]
        stable = re.sub(r"\s+", " ", text).casefold()
        task_id = hashlib.sha256(f"{len(tasks)}:{stable}".encode("utf-8")).hexdigest()[:16]
        tasks.append({"id": task_id, "title": text, "files": files,
                      "status": "done" if checked and checked.strip() else "todo"})
    return tasks


def _state_path(project: str | Path, plan_id: str) -> Path:
    from core.developer.plans import _path, _root
    root = _root(project)
    plan_path = _path(root, plan_id)
    folder = plan_path.parent
    resolved = folder.resolve()
    if root != resolved and root not in resolved.parents:
        raise ValueError("task state folder escapes the project")
    return resolved / f"{plan_id}.tasks.json"


def load_tasks(project: str | Path, plan_id: str, content: str) -> list[dict]:
    tasks = parse_tasks(content)
    path = _state_path(project, plan_id)
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
        statuses = stored.get("statuses", {}) if isinstance(stored, dict) else {}
    except (OSError, ValueError, TypeError):
        statuses = {}
    for task in tasks:
        status = statuses.get(task["id"])
        if status in STATUSES:
            task["status"] = status
    return tasks


def set_task_status(project: str | Path, plan_id: str, content: str,
                    task_id: str, status: str) -> dict:
    state = str(status).lower()
    if state not in STATUSES:
        raise ValueError("invalid task status")
    tasks = parse_tasks(content)
    ids = {task["id"] for task in tasks}
    if task_id not in ids:
        raise ValueError("task is not part of this plan")
    path = _state_path(project, plan_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        existing = json.loads(path.read_text(encoding="utf-8"))
        statuses = existing.get("statuses", {}) if isinstance(existing, dict) else {}
    except (OSError, ValueError, TypeError):
        statuses = {}
    statuses = {key: value for key, value in statuses.items()
                if key in ids and value in STATUSES}
    statuses[task_id] = state
    payload = json.dumps({"version": 1, "statuses": statuses}, indent=2) + "\n"
    fd, temporary = tempfile.mkstemp(prefix=f".{plan_id}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return {"id": task_id, "status": state}
