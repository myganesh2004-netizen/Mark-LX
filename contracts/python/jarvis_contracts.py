"""Small dependency-free adapters for the JARVIS shared contract v1.

These are export/normalization helpers only. Application policy and secret
storage remain owned by each app; no API-key values are accepted here.
"""
from __future__ import annotations

from datetime import datetime, timezone
import re
import uuid
from typing import Any, Iterable

CONTRACT_VERSION = "1.0"
SOURCE_APPS = {"mark-lviii", "jarvis-tauri"}
CAPABILITIES = {
    "text", "vision", "audio_in", "audio_out", "tool_calling", "streaming"
}
_SAFE_PREFERENCES = {
    "local_only", "morning_brief_enabled", "wake_word_enabled",
    "hud_style", "approval_policy", "push_to_talk_enabled",
}
_ID = re.compile(r"^[a-z][a-z0-9_.-]{1,63}$")


def _source_app(value: str) -> str:
    if value not in SOURCE_APPS:
        raise ValueError("unknown JARVIS source app")
    return value


def provider_ref(provider: str, model: str, capabilities: Iterable[str] = ()) -> dict[str, Any]:
    """Create safe provider metadata; callers cannot pass a credential value."""
    provider, model = str(provider).strip(), str(model).strip()
    caps = sorted(set(capabilities))
    if not provider or len(provider) > 80 or not model or len(model) > 160:
        raise ValueError("provider and model must be non-empty and within contract limits")
    if any(item not in CAPABILITIES for item in caps):
        raise ValueError("unsupported provider capability")
    return {"provider": provider, "model": model, "capabilities": caps}


def task_state(mark_status: str) -> str:
    """Map known Mark LVIII task checklist values without guessing unknown states."""
    mapping = {
        "todo": "queued", "in_progress": "running", "review": "review",
        "done": "succeeded", "blocked": "blocked",
    }
    try:
        return mapping[str(mark_status).lower()]
    except KeyError as exc:
        raise ValueError("unmapped Mark LVIII task state") from exc


def task_event(source_app: str, task_id: str, state: str, *, title: str | None = None,
               message: str | None = None, occurred_at: str | None = None) -> dict[str, Any]:
    states = {"accepted", "queued", "running", "review", "waiting_approval",
              "paused", "blocked", "succeeded", "failed", "cancelled"}
    if state not in states:
        raise ValueError("unknown shared task state")
    if not str(task_id).strip() or len(str(task_id)) > 160:
        raise ValueError("task id must be non-empty and within contract limits")
    event: dict[str, Any] = {
        "contractVersion": CONTRACT_VERSION, "eventId": str(uuid.uuid4()),
        "occurredAt": occurred_at or datetime.now(timezone.utc).isoformat(),
        "sourceApp": _source_app(source_app), "taskId": str(task_id), "state": state,
    }
    if title is not None:
        event["title"] = str(title)[:500]
    if message is not None:
        event["message"] = str(message)[:2000]
    return event


def settings_export(source_app: str, settings: dict[str, Any], *,
                    providers: Iterable[dict[str, Any]] = (),
                    enabled_capabilities: Iterable[str] = (),
                    exported_at: str | None = None) -> dict[str, Any]:
    """Build a conservative export containing allow-listed prefs and no secrets."""
    if not isinstance(settings, dict):
        raise TypeError("settings must be a mapping")
    safe = {key: settings[key] for key in _SAFE_PREFERENCES if key in settings}
    refs = [provider_ref(item["provider"], item["model"], item.get("capabilities", ()))
            for item in providers]
    enabled = sorted(set(enabled_capabilities))
    if any(not _ID.fullmatch(item) for item in enabled):
        raise ValueError("invalid capability id")
    return {
        "contractVersion": CONTRACT_VERSION, "sourceApp": _source_app(source_app),
        "exportedAt": exported_at or datetime.now(timezone.utc).isoformat(),
        "preferences": safe, "providers": refs,
        "enabledCapabilities": enabled,
    }
