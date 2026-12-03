"""Path allow-list that bounds what JARVIS file tools can touch.

System locations require R4 approval. Other paths must fall within the
user-configured allow-list (default: the current user's home directory).

No Qt imports.  Thread-safe.
"""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Union

# ── System directories that are always restricted ────────────────────────────
def _build_system_deny() -> set[Path]:
    deny = set()
    # Windows critical dirs
    for env in ("SystemRoot", "WINDIR"):
        v = os.environ.get(env)
        if v:
            deny.add(Path(v).resolve())
    # Fallback
    deny.add(Path(r"C:\Windows").resolve())
    deny.add(Path(r"C:\Program Files").resolve())
    deny.add(Path(r"C:\Program Files (x86)").resolve())
    # The app and its project may live inside the user's home directory. Access
    # to them follows the same explicit allow-list as the rest of that profile;
    # do not accidentally classify a Desktop checkout or portable install as a
    # system directory.
    return deny


SYSTEM_DENY: set[Path] = _build_system_deny()

_lock = threading.RLock()
_allowed_folders: list[Path] | None = None  # None means "not yet loaded"


# ── Load / save ───────────────────────────────────────────────────────────────

def _load_allowed() -> list[Path]:
    global _allowed_folders
    if _allowed_folders is not None:
        return _allowed_folders
    try:
        from memory import config_manager
        raw = config_manager.get_allowed_folders()
        if raw:
            _allowed_folders = [Path(p).expanduser().resolve() for p in raw]
            return _allowed_folders
    except Exception:
        pass
    # Default: user home directory
    _allowed_folders = [Path.home().resolve()]
    return _allowed_folders


def get_allowed_folders() -> list[Path]:
    """Return the current allow-list of folders."""
    with _lock:
        return list(_load_allowed())


def set_allowed_folders(paths: Union[list[Path], list[str]]) -> None:
    """Replace the allow-list and persist it."""
    global _allowed_folders
    resolved = [Path(p).expanduser().resolve() for p in paths]
    with _lock:
        _allowed_folders = resolved
    try:
        from memory import config_manager
        config_manager.save_allowed_folders([str(p) for p in resolved])
    except Exception:
        pass


# ── Scope check ───────────────────────────────────────────────────────────────

def is_allowed(path: Union[Path, str]) -> bool:
    """Return True when *path* is within the allow-list and not in SYSTEM_DENY.

    For SYSTEM_DENY paths an R4 approval is required (checked separately by the
    caller via core.approval.request_approval); this function returns False so
    the caller knows a special gate is needed.
    """
    try:
        p = Path(path).expanduser().resolve()

        # Check deny-list first
        for denied in SYSTEM_DENY:
            try:
                p.relative_to(denied)
                return False  # inside a system-denied directory
            except ValueError:
                pass

        # Check allow-list
        allowed = get_allowed_folders()
        for folder in allowed:
            try:
                p.relative_to(folder)
                return True
            except ValueError:
                pass

        return False
    except Exception:
        return False


def is_system_deny(path: Union[Path, str]) -> bool:
    """Return True when *path* is inside a SYSTEM_DENY directory."""
    try:
        p = Path(path).expanduser().resolve()
        for denied in SYSTEM_DENY:
            try:
                p.relative_to(denied)
                return True
            except ValueError:
                pass
        return False
    except Exception:
        return False
