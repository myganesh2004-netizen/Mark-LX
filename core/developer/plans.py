"""Persistent, project-local implementation plans and approval gate."""
from __future__ import annotations

import os
import re
import tempfile
import time
import uuid
from pathlib import Path


_STATUSES = {"draft", "approved", "building", "completed", "cancelled"}
_FRONT = re.compile(r"\A---\r?\nid: ([a-f0-9]{32})\r?\nstatus: ([a-z]+)\r?\nupdated: ([0-9.]+)\r?\n---\r?\n", re.I)


def _root(project: str | Path) -> Path:
    root = Path(project).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("project root must be a folder")
    return root


def _path(root: Path, plan_id: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{32}", str(plan_id)):
        raise ValueError("invalid plan id")
    folder = root / ".jarvis" / "plans"
    resolved_folder = folder.resolve()
    if resolved_folder != root and root not in resolved_folder.parents:
        raise ValueError("plan folder escapes the project")
    target = resolved_folder / f"{plan_id}.md"
    if target.parent != resolved_folder:
        raise ValueError("plan path escapes the project")
    return target


def _parse(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    match = _FRONT.match(text)
    if not match:
        raise ValueError("plan metadata is invalid")
    plan_id, status, updated = match.groups()
    if status not in _STATUSES:
        raise ValueError("plan status is invalid")
    return {"id": plan_id, "status": status, "updated": float(updated),
            "content": text[match.end():], "path": str(path)}


def save_plan(project: str | Path, content: str, status: str = "draft",
              plan_id: str = "") -> dict:
    root = _root(project)
    state = str(status).lower()
    if state not in _STATUSES:
        raise ValueError("invalid plan status")
    pid = str(plan_id or uuid.uuid4().hex)
    target = _path(root, pid)
    target.parent.mkdir(parents=True, exist_ok=True)
    updated = time.time()
    body = str(content or "").strip()
    text = f"---\nid: {pid}\nstatus: {state}\nupdated: {updated:.6f}\n---\n{body}\n"
    fd, temporary = tempfile.mkstemp(prefix=f".{pid}.", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return _parse(target)


def get_plan(project: str | Path, plan_id: str) -> dict:
    root = _root(project)
    return _parse(_path(root, plan_id))


def list_plans(project: str | Path) -> list[dict]:
    root = _root(project)
    folder = root / ".jarvis" / "plans"
    if not folder.is_dir():
        return []
    plans = []
    for path in folder.glob("*.md"):
        try:
            plan = _parse(path)
            if path.resolve() == _path(root, plan["id"]):
                plans.append(plan)
        except Exception:
            continue
    return sorted(plans, key=lambda plan: plan["updated"], reverse=True)


def is_approved(project: str | Path, plan_id: str = "") -> bool:
    try:
        if plan_id:
            return get_plan(project, plan_id).get("status") in {"approved", "building"}
        return any(plan.get("status") in {"approved", "building"}
                   for plan in list_plans(project))
    except Exception:
        return False


def set_status(project: str | Path, plan_id: str, status: str) -> dict:
    plan = get_plan(project, plan_id)
    return save_plan(project, plan["content"], status=status, plan_id=plan_id)
