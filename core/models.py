"""Versioned remote-updateable Gemini model configuration."""
from __future__ import annotations

import json
from pathlib import Path
import sys

_base = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
_path = _base / "config" / "models.json"

DEFAULTS = {
    "schema_version": 1,
    "live": ["gemini-3.8-live", "gemini-3.1-flash-live-preview", "gemini-2.5-flash-native-audio-preview-12-2025"],
    "fast": ["gemini-2.5-flash"],
    "smart": ["gemini-2.5-pro"],
    "search": ["gemini-2.5-flash"],
    "vision": ["gemini-2.5-flash"],
}


def load() -> dict:
    try:
        if _path.exists():
            data = json.loads(_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for key, value in DEFAULTS.items():
                    data.setdefault(key, value)
                return data
    except Exception:
        pass
    return dict(DEFAULTS)


def save(data: dict) -> bool:
    try:
        data = dict(data)
        data["schema_version"] = 1
        _path.parent.mkdir(parents=True, exist_ok=True)
        _path.write_text(json.dumps(data, indent=4), encoding="utf-8")
        return True
    except Exception:
        return False
