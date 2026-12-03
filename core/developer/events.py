"""Typed, in-process events for a single Developer Mode session."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import re
import threading
import time
import uuid
from typing import Any


EVENT_TYPES = frozenset({
    "session.started",
    "project.selected",
    "project.trust_granted",
    "project.trust_revoked",
    "checkpoint.created",
    "checkpoint.reviewed",
    "checkpoint.restored",
    "plan.updated",
    "plan.approved",
    "task.updated",
    "agent.started",
    "agent.finished",
    "policy.updated",
    "chat.requested",
    "command.approved",
    "process.started",
    "process.output",
    "process.stop_requested",
    "process.exited",
    "process.error",
    "preview.detected",
    "preview.opened",
})
_LOG_LOCK = threading.Lock()
_LOG_MAX_BYTES = 2_000_000
_LOG_MAX_EVENTS = 5000
_PRIVATE_FIELDS = {"command", "message", "output", "stdout", "stderr",
                   "result", "request", "prompt", "text"}


@dataclass(frozen=True)
class DeveloperEvent:
    event_id: str
    session_id: str
    project: str
    type: str
    time: float
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def new_session_id() -> str:
    return uuid.uuid4().hex


def emit(event_type: str, session_id: str, project: str = "", **data) -> DeveloperEvent:
    """Create a validated event and publish it on the app's in-process bus."""
    kind = str(event_type)
    if kind not in EVENT_TYPES:
        raise ValueError(f"unknown developer event type: {kind}")
    event = DeveloperEvent(
        event_id=uuid.uuid4().hex,
        session_id=str(session_id),
        project=str(project or ""),
        type=kind,
        time=time.time(),
        data=dict(data),
    )
    from core import events
    events.emit("developer.event", event.to_dict())
    _persist(event)
    return event


def _session_log_path(project: str | Path, session_id: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{32}", str(session_id)):
        raise ValueError("invalid developer session id")
    root = Path(project).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("project root must be a folder")
    directory = root / ".jarvis" / "sessions"
    resolved_directory = directory.resolve()
    if root != resolved_directory and root not in resolved_directory.parents:
        raise ValueError("session log path escapes the project")
    return resolved_directory / f"{session_id}.jsonl"


def _persist(event: DeveloperEvent) -> None:
    """Store a bounded project-local event record, omitting message/output text."""
    if not event.project:
        return
    try:
        path = _session_log_path(event.project, event.session_id)
        safe_data = {key: value for key, value in event.data.items()
                     if key.casefold() not in _PRIVATE_FIELDS and
                     isinstance(value, (str, int, float, bool, type(None)))}
        for key, value in event.data.items():
            if key.casefold() in _PRIVATE_FIELDS:
                safe_data[f"{key}_length"] = len(str(value))
        row = {"event_id": event.event_id, "session_id": event.session_id,
               "project": event.project, "type": event.type,
               "time": event.time, "data": safe_data}
        encoded = json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
        with _LOG_LOCK:
            if path.exists():
                if path.is_symlink() or path.stat().st_size >= _LOG_MAX_BYTES:
                    return
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(encoded)
    except Exception:
        # Event delivery to the live app bus must continue if local history is unavailable.
        return


def read_session_events(project: str | Path, session_id: str) -> list[dict]:
    path = _session_log_path(project, session_id)
    if not path.is_file() or path.is_symlink() or path.stat().st_size > _LOG_MAX_BYTES:
        return []
    rows = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if len(rows) >= _LOG_MAX_EVENTS:
                break
            try:
                row = json.loads(line)
                if row.get("session_id") == session_id and row.get("type") in EVENT_TYPES:
                    rows.append(row)
            except (ValueError, TypeError):
                continue
    return rows


def list_sessions(project: str | Path) -> list[dict]:
    root = Path(project).expanduser().resolve(strict=True)
    directory = root / ".jarvis" / "sessions"
    if not directory.is_dir() or directory.is_symlink():
        return []
    sessions = []
    for path in directory.glob("*.jsonl"):
        if not re.fullmatch(r"[a-f0-9]{32}", path.stem) or path.is_symlink():
            continue
        rows = read_session_events(root, path.stem)
        if rows:
            sessions.append({"session_id": path.stem, "events": len(rows),
                             "started": rows[0]["time"], "updated": rows[-1]["time"]})
    return sorted(sessions, key=lambda item: item["updated"], reverse=True)
