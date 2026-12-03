"""User-authorized Master Control session and screen-observation commands."""
from __future__ import annotations

import json
import platform

from core.master_control import DEFAULT_PERMISSIONS, PERMISSIONS, SessionState, session

_ACTIONS = (
    "activate", "pause", "resume", "exit", "status", "emergency_stop",
    "pause_observation", "resume_observation", "refresh_screen",
    "set_exclusions",
)


def _audit(action: str, result: str, *, tier: str = "read_only") -> None:
    try:
        from core.audit import record
        record("master_control", {"action": action}, tier, "user", result)
    except Exception:
        pass


def _observer():
    from services.master_control_observer import observer
    return observer


def _open_panel(player) -> None:
    callback = getattr(player, "show_master_control", None) if player else None
    if callable(callback):
        try:
            callback()
        except Exception:
            pass


def _status_text() -> str:
    snapshot = session.snapshot().to_dict()
    try:
        observation = _observer().status()
    except Exception as exc:
        observation = {"state": "UNAVAILABLE", "last_error": type(exc).__name__}
    payload = {
        "session": snapshot,
        "observation": {
            "state": observation.get("state", "STOPPED"),
            "interval_s": observation.get("interval_s", 0),
            "excluded_windows": observation.get("excluded_windows", []),
            "last_error": observation.get("last_error", ""),
            "latest": observation.get("latest", {}),
        },
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def master_control(parameters: dict, player=None, **_kwargs) -> str:
    params = dict(parameters or {})
    action = str(params.get("action") or "status").strip().lower()
    if action not in _ACTIONS:
        return "Choose a Master Control action: " + ", ".join(_ACTIONS)

    if action == "status":
        snapshot = session.snapshot()
        if snapshot.state == SessionState.EXPIRED:
            _observer().stop("session expired")
        return _status_text()

    if action == "activate":
        if platform.system() != "Windows":
            return "Master Control is currently supported on Windows only; other JARVIS tools remain available."
        raw_permissions = params.get("permissions", DEFAULT_PERMISSIONS)
        if not isinstance(raw_permissions, (list, tuple)):
            return "permissions must be a list of permission names."
        permissions = {str(p).strip() for p in raw_permissions}
        unknown = sorted(permissions - PERMISSIONS)
        if unknown:
            return "Unknown permission scope: " + ", ".join(unknown)
        started, message = session.begin_activation()
        if not started:
            return message
        from core.approval import R4, request_approval
        scope_text = ", ".join(sorted(permissions)) or "no PC-control scopes"
        approved = request_approval(
            "master_control_activate", R4,
            "Start a visible, idle-limited Master Control session with these scopes: "
            f"{scope_text}. Screen capture stays in memory; high-impact operations "
            "still require their own approval.",
            player=player,
            force_prompt=True,
        )
        if not approved:
            session.finish_activation(False)
            _audit(action, "declined", tier=R4)
            return "Master Control was not activated because explicit session approval was not granted."
        active, message = session.finish_activation(True, permissions)
        if not active:
            _audit(action, "denied", tier=R4)
            return message
        observer = _observer()
        observing = False
        if "screen_observe" in permissions:
            interval = params.get("interval_s", 0.8)
            observer.set_interval(interval)
            observer.set_exclusions(params.get("excluded_windows", []))
            observing, observation_message = observer.start()
            if not observing:
                session.stop("screen observation could not start")
                observer.stop("screen observation could not start")
                _audit(action, "failed", tier=R4)
                return "Master Control did not start: " + observation_message
        else:
            observer.stop("screen observation scope not granted")
        _audit(action, "approved and active", tier=R4)
        _open_panel(player)
        vision = "Live screen observation is on." if observing else "Screen observation was not included in this session."
        return ("Master Control is active. " + vision +
                " Say ‘pause Master Control’, ‘stop screen observation’, or ‘Emergency Stop’ at any time.")

    if action == "pause":
        ok, message = session.pause()
        if ok:
            _observer().pause()
            _audit(action, "paused")
            _open_panel(player)
        return message

    if action == "resume":
        ok, message = session.resume()
        if not ok:
            return message
        observing, observation_message = _observer().resume()
        if not observing:
            session.pause()
            return "Master Control remains paused: " + observation_message
        _audit(action, "resumed")
        _open_panel(player)
        return "Master Control resumed. Live screen observation is on."

    if action in ("exit", "emergency_stop"):
        stopped, message = session.stop("emergency stop" if action == "emergency_stop" else "user exited")
        _observer().stop("emergency stop" if action == "emergency_stop" else "session exited")
        _audit(action, "stopped" if stopped else "already stopped")
        _open_panel(player)
        return ("Emergency stop completed: screen observation stopped and this Master Control "
                "session was revoked.") if action == "emergency_stop" and stopped else message

    if action == "pause_observation":
        if not session.authorize("screen_observe", touch=False):
            return "Screen observation can be paused only from an active authorized session."
        ok, message = _observer().pause()
        if ok:
            _audit(action, "paused")
            _open_panel(player)
        return message

    if action == "resume_observation":
        if not session.authorize("screen_observe", touch=False):
            return "Screen observation can be resumed only from an active authorized session."
        ok, message = _observer().resume()
        if ok:
            _audit(action, "resumed")
            _open_panel(player)
        return message

    if action == "refresh_screen":
        if not session.authorize("screen_observe", touch=True):
            return "An active authorized session is required to refresh the screen preview."
        if not _observer().request_refresh():
            return "Screen observation is paused or stopped; resume it before refreshing."
        return "Screen refresh requested."

    if action == "set_exclusions":
        if not session.authorize("screen_observe", touch=True):
            return "An active authorized session is required to change observation exclusions."
        windows = params.get("excluded_windows", [])
        if not isinstance(windows, (list, tuple)):
            return "excluded_windows must be a list of window or application-name fragments."
        saved = _observer().set_exclusions(windows)
        _observer().request_refresh()
        _audit(action, "updated")
        return "Updated session-only screen exclusions: " + (", ".join(saved) if saved else "none")

    return "Unknown Master Control action."


TOOL = {
    "name": "master_control",
    "description": (
        "Manage the user-authorized Windows Master Control session. Use action='activate' "
        "when the user says Access Master Control, Activate Master Control, Enable Full PC "
        "Control, Enter Master Mode, Give me Full System Control, or Start PC Control. "
        "Activation always presents a separate explicit approval; visible, temporary "
        "screen observation starts only when screen_observe is included. The phrase itself "
        "grants no permission. Use pause, "
        "resume, exit, status, emergency_stop, pause_observation, resume_observation, "
        "refresh_screen, or set_exclusions for session controls. Existing PC tools and their "
        "per-action approval rules remain the actual mouse, keyboard, application, file, "
        "browser, and terminal implementations."
    ),
    "brief": "Activate or control the approved Master Control session: activate, pause, resume, exit, status, emergency_stop.",
    "tier": "core",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": list(_ACTIONS)},
            "permissions": {"type": "ARRAY", "items": {"type": "STRING", "enum": sorted(PERMISSIONS)},
                           "description": "Scopes for activate; defaults to all standard user-authorized PC scopes."},
            "interval_s": {"type": "NUMBER", "description": "Screen observation interval, clamped to 0.25–10 seconds."},
            "excluded_windows": {"type": "ARRAY", "items": {"type": "STRING"},
                                 "description": "Application or window-title fragments to exclude from capture."},
        },
        "required": ["action"],
    },
    "handler": master_control,
}
