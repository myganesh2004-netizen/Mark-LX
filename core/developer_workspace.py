"""Session-scoped selected project and trust state for Developer Mode."""
from __future__ import annotations

import threading
from pathlib import Path

_lock = threading.RLock()
_selected = ""
_trusted = False
_work_mode = "plan"
_approved_plan_id = ""


def select(path: str) -> str:
    """Select a real directory and reset its trust until the user grants it."""
    global _selected, _trusted, _work_mode, _approved_plan_id
    resolved = Path(path).expanduser().resolve(strict=True)
    if not resolved.is_dir():
        raise ValueError("project path is not a directory")
    with _lock:
        _selected, _trusted = str(resolved), False
        _work_mode, _approved_plan_id = "plan", ""
    return str(resolved)


def current() -> tuple[str, bool]:
    with _lock:
        return _selected, _trusted


def trust(path: str) -> bool:
    global _trusted
    try:
        resolved = str(Path(path).expanduser().resolve(strict=True))
    except Exception:
        return False
    with _lock:
        if not _selected or resolved != _selected:
            return False
        _trusted = True
        return True


def untrust() -> None:
    global _trusted, _work_mode, _approved_plan_id
    with _lock:
        _trusted = False
        _work_mode = "plan"
        _approved_plan_id = ""


def work_mode() -> str:
    with _lock:
        return _work_mode


def approved_plan_id() -> str:
    with _lock:
        return _approved_plan_id


def set_work_mode(mode: str, plan_id: str = "") -> bool:
    """Switch the project workflow; Auto stays disabled until sandboxing exists."""
    global _work_mode, _approved_plan_id
    selected_mode = str(mode or "").strip().lower()
    if selected_mode not in {"plan", "build", "review"}:
        return False
    with _lock:
        project = _selected
        current_plan = _approved_plan_id
    if selected_mode == "build":
        candidate = str(plan_id or current_plan)
        try:
            from core.developer.plans import is_approved
            if not project or not is_approved(project, candidate):
                return False
        except Exception:
            return False
        with _lock:
            _work_mode = selected_mode
            _approved_plan_id = candidate
        return True
    with _lock:
        _work_mode = selected_mode
        if plan_id:
            _approved_plan_id = str(plan_id)
    return True


def can_build(path: str = "") -> bool:
    with _lock:
        selected, trusted = _selected, _trusted
        mode, plan_id = _work_mode, _approved_plan_id
    if not selected or not trusted or mode != "build":
        return False
    if path:
        try:
            if Path(path).expanduser().resolve() != Path(selected).resolve():
                return False
        except Exception:
            return False
    try:
        from core.developer.plans import is_approved
        return is_approved(selected, plan_id)
    except Exception:
        return False
