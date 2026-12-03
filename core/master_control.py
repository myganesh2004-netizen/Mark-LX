"""Session state and permission grants for JARVIS Master Control.

This module contains no Qt or screen-capture imports. It is the backend source
of truth for whether a Master Control operation is allowed; the UI is only a
view and cannot grant permissions by changing its own state.
"""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Iterable


class SessionState(str, Enum):
    INACTIVE = "INACTIVE"
    ACTIVATION_PENDING = "ACTIVATION_PENDING"
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    STOPPED = "STOPPED"
    EXPIRED = "EXPIRED"


PERMISSIONS = frozenset({
    "screen_observe",
    "input",
    "applications",
    "files",
    "terminal",
    "system_info",
    "browser",
    "automation",
})
DEFAULT_PERMISSIONS = tuple(sorted(PERMISSIONS))
DEFAULT_IDLE_TIMEOUT_S = 30 * 60

_TOOL_SCOPES = {
    "computer_control": "input", "desktop_control": "input",
    "window_manager": "input", "screen_recorder": "screen_observe",
    "computer_settings": "system_info", "screen_processor": "screen_observe",
    "screen_process": "screen_observe", "system_status": "system_info",
    "open_app": "applications", "browser_control": "browser",
    "file_processor": "files", "file_controller": "files",
    "system_monitor": "system_info",
    "system_shell": "terminal", "process_manager": "terminal",
    "service_manager": "terminal", "package_manager": "terminal",
}
for _tool_name in (
    "file_index_search", "file_organizer", "duplicate_cleaner", "backup_assistant",
    "disk_manager", "clipboard_history", "file_watcher",
):
    _TOOL_SCOPES[_tool_name] = "files"
for _tool_name in ("network_tools", "bluetooth_devices", "app_usage_tracker"):
    _TOOL_SCOPES[_tool_name] = "system_info"
for _tool_name in ("media_control", "screen_agent", "computer_vision"):
    _TOOL_SCOPES[_tool_name] = "input"
for _tool_name in ("background_tasks", "multi_step_agent", "routines",
                   "macro_recorder"):
    _TOOL_SCOPES[_tool_name] = "automation"
for _tool_name in ("ocr_screen", "jarvis_desktop"):
    _TOOL_SCOPES[_tool_name] = "screen_observe"
for _tool_name in ("docker_control", "startup_manager", "power_profiles",
                   "package_manager", "service_manager", "process_manager",
                   "system_shell"):
    _TOOL_SCOPES[_tool_name] = "terminal"
for _tool_name in ("gmail_control", "email_digest"):
    _TOOL_SCOPES[_tool_name] = "browser"


def authorize_tool_call(name: str) -> str | None:
    """Gate mapped desktop tools only while a Master Control session is in use.

    Outside that opt-in session the existing JARVIS approval model is preserved.
    """
    scope = _TOOL_SCOPES.get(str(name or ""))
    if not scope or str(name) == "master_control":
        return None
    current = session.snapshot()
    if current.state in (SessionState.INACTIVE, SessionState.STOPPED,
                         SessionState.EXPIRED, SessionState.ACTIVATION_PENDING):
        return None
    if not session.authorize(scope):
        return (f"Master Control blocked '{name}': this session is paused, "
                f"expired, or lacks the '{scope}' permission.")
    return None


@dataclass(frozen=True)
class SessionSnapshot:
    state: SessionState
    session_id: str
    permissions: tuple[str, ...]
    reason: str
    started_at: float
    last_activity: float
    expires_in_s: float

    def to_dict(self) -> dict:
        return {
            "state": self.state.value,
            "session_id": self.session_id,
            "permissions": list(self.permissions),
            "reason": self.reason,
            "started_at": self.started_at,
            "last_activity": self.last_activity,
            "expires_in_s": self.expires_in_s,
        }


class MasterControlSession:
    """Thread-safe single-session state machine with idle expiration."""

    def __init__(self, *, idle_timeout_s: float = DEFAULT_IDLE_TIMEOUT_S,
                 clock: Callable[[], float] = time.monotonic):
        self._lock = threading.RLock()
        self._clock = clock
        self._idle_timeout = max(1.0, float(idle_timeout_s))
        self._state = SessionState.INACTIVE
        self._session_id = ""
        self._permissions: frozenset[str] = frozenset()
        self._reason = ""
        self._started_at = 0.0
        self._last_activity = 0.0

    def _emit(self, event: str, payload: dict) -> None:
        try:
            from core.events import emit
            emit(event, payload)
        except Exception:
            pass

    def _expire_locked(self, now: float) -> bool:
        if (self._state in (SessionState.ACTIVE, SessionState.PAUSED)
                and now - self._last_activity >= self._idle_timeout):
            self._state = SessionState.EXPIRED
            self._reason = "idle timeout"
            self._permissions = frozenset()
            return True
        return False

    def begin_activation(self) -> tuple[bool, str]:
        now = self._clock()
        expired = False
        with self._lock:
            expired = self._expire_locked(now)
            if self._state == SessionState.ACTIVE:
                result = (False, "Master Control is already active.")
            elif self._state == SessionState.PAUSED:
                result = (False, "Master Control is paused; resume or exit the current session.")
            elif self._state == SessionState.ACTIVATION_PENDING:
                result = (False, "A Master Control activation is already pending.")
            else:
                self._state = SessionState.ACTIVATION_PENDING
                self._session_id = uuid.uuid4().hex
                self._permissions = frozenset()
                self._reason = "waiting for explicit user approval"
                self._started_at = 0.0
                self._last_activity = now
                result = (True, "Activation approval is pending.")
                snapshot = self._snapshot_locked(now)
        if expired:
            self._emit("master_control.state", self.snapshot().to_dict())
        if result[0]:
            self._emit("master_control.state", snapshot.to_dict())
        return result

    def finish_activation(self, approved: bool,
                          permissions: Iterable[str] | None = None) -> tuple[bool, str]:
        now = self._clock()
        granted = frozenset(permissions if permissions is not None else DEFAULT_PERMISSIONS)
        unknown = granted - PERMISSIONS
        with self._lock:
            if self._state != SessionState.ACTIVATION_PENDING:
                return False, "There is no pending Master Control activation."
            if unknown:
                self._state = SessionState.STOPPED
                self._reason = "invalid permission scope"
                self._permissions = frozenset()
                message = "Unknown Master Control permission scope."
            elif not approved:
                self._state = SessionState.STOPPED
                self._reason = "activation declined"
                self._permissions = frozenset()
                message = "Master Control activation was declined."
            else:
                try:
                    from core.kill_switch import is_engaged
                    if is_engaged():
                        self._state = SessionState.STOPPED
                        self._reason = "read-only kill switch is engaged"
                        self._permissions = frozenset()
                        message = "Master Control cannot start while read-only mode is engaged."
                    else:
                        self._state = SessionState.ACTIVE
                        self._permissions = granted
                        self._reason = "authorized session"
                        self._started_at = self._last_activity = now
                        message = "Master Control is active."
                except Exception:
                    self._state = SessionState.STOPPED
                    self._reason = "could not verify the kill switch"
                    self._permissions = frozenset()
                    message = "Master Control could not verify the read-only safety control."
            snapshot = self._snapshot_locked(now)
        self._emit("master_control.state", snapshot.to_dict())
        return self._state == SessionState.ACTIVE, message

    def pause(self) -> tuple[bool, str]:
        return self._transition((SessionState.ACTIVE,), SessionState.PAUSED, "paused")

    def resume(self) -> tuple[bool, str]:
        now = self._clock()
        with self._lock:
            expired = self._expire_locked(now)
            if self._state != SessionState.PAUSED:
                result = (False, f"Cannot resume Master Control while it is {self._state.value.lower()}.")
            else:
                self._state = SessionState.ACTIVE
                self._last_activity = now
                self._reason = "resumed"
                result = (True, "Master Control resumed.")
            snapshot = self._snapshot_locked(now)
        if expired or result[0]:
            self._emit("master_control.state", snapshot.to_dict())
        return result

    def stop(self, reason: str = "exited") -> tuple[bool, str]:
        now = self._clock()
        with self._lock:
            self._expire_locked(now)
            if self._state in (SessionState.INACTIVE, SessionState.STOPPED,
                               SessionState.EXPIRED):
                result = (False, f"Master Control is already {self._state.value.lower()}.")
            elif self._state == SessionState.ACTIVATION_PENDING:
                self._state = SessionState.STOPPED
                self._permissions = frozenset()
                self._reason = str(reason or "activation cancelled")[:160]
                result = (True, "Pending activation cancelled.")
            else:
                self._state = SessionState.STOPPED
                self._permissions = frozenset()
                self._reason = str(reason or "stopped")[:160]
                result = (True, "Master Control stopped.")
            snapshot = self._snapshot_locked(now)
        if result[0]:
            self._emit("master_control.state", snapshot.to_dict())
        return result

    def authorize(self, permission: str, *, touch: bool = True) -> bool:
        now = self._clock()
        with self._lock:
            expired = self._expire_locked(now)
            allowed = (
                self._state == SessionState.ACTIVE
                and permission in self._permissions
            )
            if allowed:
                try:
                    from core.kill_switch import is_engaged
                    if is_engaged() and permission not in {"screen_observe", "system_info"}:
                        allowed = False
                except Exception:
                    allowed = False
            if allowed and touch:
                self._last_activity = now
            snapshot = self._snapshot_locked(now)
        if expired:
            self._emit("master_control.state", snapshot.to_dict())
        return allowed

    def touch(self) -> bool:
        now = self._clock()
        with self._lock:
            expired = self._expire_locked(now)
            active = self._state == SessionState.ACTIVE
            if active:
                self._last_activity = now
            snapshot = self._snapshot_locked(now)
        if expired:
            self._emit("master_control.state", snapshot.to_dict())
        return active

    def snapshot(self) -> SessionSnapshot:
        now = self._clock()
        with self._lock:
            expired = self._expire_locked(now)
            snapshot = self._snapshot_locked(now)
        if expired:
            self._emit("master_control.state", snapshot.to_dict())
        return snapshot

    def _transition(self, expected: tuple[SessionState, ...], target: SessionState,
                    reason: str) -> tuple[bool, str]:
        now = self._clock()
        with self._lock:
            expired = self._expire_locked(now)
            if self._state not in expected:
                result = (False, f"Cannot {reason} Master Control while it is {self._state.value.lower()}.")
            else:
                self._state = target
                self._reason = reason
                self._last_activity = now
                result = (True, f"Master Control {reason}.")
            snapshot = self._snapshot_locked(now)
        if expired or result[0]:
            self._emit("master_control.state", snapshot.to_dict())
        return result

    def _snapshot_locked(self, now: float) -> SessionSnapshot:
        if self._state in (SessionState.ACTIVE, SessionState.PAUSED):
            expires = max(0.0, self._idle_timeout - (now - self._last_activity))
        else:
            expires = 0.0
        return SessionSnapshot(
            state=self._state,
            session_id=self._session_id,
            permissions=tuple(sorted(self._permissions)),
            reason=self._reason,
            started_at=self._started_at,
            last_activity=self._last_activity,
            expires_in_s=expires,
        )


session = MasterControlSession()
