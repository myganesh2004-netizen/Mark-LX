"""
core/config_schema.py – Mark LVIII config validation and migration.

Defines the canonical schema for config/api_keys.json (non-secret settings),
validates data against it, and migrates older versions forward.

THREADING: All public functions are pure / stateless; call from any thread.
"""
from __future__ import annotations

import copy
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

# ── Paths ────────────────────────────────────────────────────────────────────
if getattr(sys, "frozen", False):
    _BASE = Path(sys.executable).parent
else:
    _BASE = Path(__file__).resolve().parent.parent

CONFIG_PATH = _BASE / "config" / "api_keys.json"

# ── Schema definition ─────────────────────────────────────────────────────────
# Each entry: (type_or_tuple_of_types, default, optional_validator_fn)
#
# "schema_version" is always present in valid configs (added by migrate_config).
# Secret fields (gemini_api_key, provider creds) are NOT listed here because they
# live in the secrets store after migration.

CURRENT_VERSION: int = 2

SCHEMA: dict[str, tuple] = {
    "schema_version":           (int,   CURRENT_VERSION),
    "assistant_name":           (str,   "JARVIS"),
    "user_name":                (str,   ""),
    "voice_name":               (str,   "Charon"),
    "wake_word_enabled":        (bool,  False),
    "push_to_talk_enabled":     (bool,  False),
    "hud_style":                (str,   "face"),
    "ui_scale":                 (float, 0.0),
    "thinking_enabled":         (bool,  False),
    "proactive_audio":          (bool,  True),
    "media_resolution":         (str,   "medium"),
    "morning_brief_enabled":    (bool,  True),
    "local_only":               (bool,  False),
    "input_device":             (str,   ""),
    "output_device":            (str,   ""),
    "turn_tuning":              (dict,  {}),
    "plugins_enabled":          (dict,  {}),
    "plugin_config":            (dict,  {}),
    "providers":                (dict,  {}),
}

# Fields that are ALLOWED in the config but not schema-validated (pass through).
_PASS_THROUGH = {"gemini_api_key"}  # may still appear pre-migration; leave alone


def _coerce(value: Any, expected_type) -> Any:
    """Try to coerce *value* to *expected_type*; return value unchanged on failure."""
    if isinstance(value, expected_type):
        return value
    try:
        if expected_type is bool:
            return bool(value)
        if expected_type is int:
            return int(value)
        if expected_type is float:
            return float(value)
        if expected_type is str:
            return str(value)
        if expected_type is dict:
            if isinstance(value, dict):
                return value
    except (TypeError, ValueError):
        pass
    return value


def validate_config(data: dict) -> tuple[dict, list[str]]:
    """
    Validate *data* against SCHEMA.

    Returns (valid_data, errors) where:
    - valid_data has defaults filled in and types coerced where possible.
    - errors is a list of human-readable problem descriptions (empty = clean).

    Unknown keys are preserved unchanged.
    """
    if not isinstance(data, dict):
        data = {}

    result = dict(data)  # preserve unknown keys
    errors: list[str] = []

    for field, (ftype, default) in SCHEMA.items():
        if field not in result:
            result[field] = copy.deepcopy(default)
            continue
        val = result[field]
        if not isinstance(val, ftype):
            coerced = _coerce(val, ftype)
            if isinstance(coerced, ftype):
                result[field] = coerced
            else:
                errors.append(
                    f"Field '{field}': expected {ftype.__name__}, "
                    f"got {type(val).__name__} – reset to default"
                )
                result[field] = copy.deepcopy(default)

    return result, errors


def migrate_config(data: dict, from_version: int) -> dict:
    """
    Migrate *data* from *from_version* forward to CURRENT_VERSION.

    Each migration step is a small function that transforms the dict in place.
    Returns the migrated dict (modified in-place, also returned for chaining).
    """
    if not isinstance(data, dict):
        data = {}

    # v0/v1 → v2: add schema_version field; nothing else changes structurally.
    if from_version < 2:
        data.setdefault("schema_version", CURRENT_VERSION)

    data["schema_version"] = CURRENT_VERSION
    return data


def load_or_repair_config() -> dict:
    """
    Read config/api_keys.json.

    - If the file does not exist, return a default config (does NOT write it).
    - If the file is corrupt, back it up to api_keys.json.bak.<timestamp>,
      write a clean default, log the error, and return defaults.
    - If the file is valid, run validate + migrate and return the result.
    - Never raises.
    """
    # Deferred import to avoid circular dependency; logger may not exist yet.
    try:
        from core.logger import get_logger
        _log = get_logger(__name__)
    except Exception:
        _log = None

    def _warn(msg: str) -> None:
        if _log:
            try:
                _log.warning(msg)
            except Exception:
                pass

    defaults, _ = validate_config({})

    if not CONFIG_PATH.exists():
        return defaults

    # Try reading.
    raw = None
    for _ in range(3):
        try:
            raw = CONFIG_PATH.read_text(encoding="utf-8")
            break
        except OSError:
            import time as _t; _t.sleep(0.05)

    if raw is None:
        _warn("config: could not read api_keys.json")
        return defaults

    # Try parsing.
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("root is not a dict")
    except (json.JSONDecodeError, ValueError) as exc:
        ts = int(time.time())
        bak = CONFIG_PATH.with_name(f"{CONFIG_PATH.name}.bak.{ts}")
        try:
            os.replace(CONFIG_PATH, bak)
            # Write clean defaults.
            CONFIG_PATH.write_text(json.dumps(defaults, indent=4), encoding="utf-8")
        except Exception:
            pass
        _warn(f"config: api_keys.json was corrupt ({exc}); backed up to {bak.name}, wrote defaults")
        return dict(defaults)

    # Migrate if needed.
    ver = data.get("schema_version", 1)
    try:
        ver = int(ver)
    except (TypeError, ValueError):
        ver = 1
    if ver < CURRENT_VERSION:
        data = migrate_config(data, ver)

    valid, errors = validate_config(data)
    for err in errors:
        _warn(f"config validation: {err}")
    return valid
