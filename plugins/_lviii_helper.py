"""Shared helpers for Mark LVIII plugins. Never a plugin itself."""
from __future__ import annotations

import json
from core.approval import request_approval


def approval(tool: str, tier: str, description: str, player) -> bool:
    try:
        return bool(request_approval(tool, tier, description, player))
    except Exception:
        return False


def payload(name: str, description: str, properties: dict, required: list[str] | None = None, tier: str = "core"):
    return {
        "name": name,
        "description": description,
        "brief": description[:160],
        "tier": tier,
        "parameters": {
            "type": "OBJECT",
            "properties": properties,
            "required": required or [],
        },
    }


def json_result(status: str, action: str, **facts) -> str:
    try:
        from core.outcome import done, failed, unverified, started, ask
        if status == "done":
            return done(action, **facts)
        if status == "started":
            return started(action, **facts)
        if status == "unverified":
            return unverified(action, str(facts.pop("reason", "could not verify")), **facts)
        return failed(action, str(facts.pop("reason", "the action failed")), **facts)
    except Exception:
        return json.dumps({"status": status, "action": action, **facts})
