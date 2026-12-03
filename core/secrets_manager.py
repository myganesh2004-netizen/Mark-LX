"""
core/secrets_manager.py – Mark LVIII secrets layer.

Stores sensitive values (API keys, provider tokens) in the OS keyring when
available, falling back to an encrypted JSON file (Fernet / cryptography).
Keeps non-secret settings in config/api_keys.json untouched.

THREADING: This module is safe to call from any thread.  It never touches Qt.
LOGGING:   Secret values are NEVER written to any log.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import threading
import time
from pathlib import Path

# ── Paths ────────────────────────────────────────────────────────────────────
if getattr(sys, "frozen", False):
    _BASE = Path(sys.executable).parent
else:
    _BASE = Path(__file__).resolve().parent.parent

_CONFIG_DIR   = _BASE / "config"
_VAULT_FILE   = _CONFIG_DIR / "secrets.enc"
_KEYFILE      = _CONFIG_DIR / "secrets.key"   # Fernet key (base64, one line)

# Service name used with the OS keyring.
_KEYRING_SVC  = "JARVIS-Mark-LVIII"

# Keys that live in the secrets store (not in api_keys.json).
SECRET_KEYS = frozenset({
    "gemini_api_key",
    # provider credential keys – stored under "provider_cred:<id>:<field>"
})

_lock = threading.RLock()

# ── Optional keyring ──────────────────────────────────────────────────────────
def _try_import_keyring():
    try:
        import keyring  # noqa: F401
        return keyring
    except ImportError:
        return None

_keyring_mod = None   # lazily resolved once

def _keyring():
    global _keyring_mod
    if _keyring_mod is None:
        _keyring_mod = _try_import_keyring() or False   # False = not available
    return _keyring_mod if _keyring_mod else None

# ── Fernet fall-back ──────────────────────────────────────────────────────────
def _get_fernet():
    """Return a Fernet instance, creating a fresh key if needed."""
    from cryptography.fernet import Fernet
    _CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if _KEYFILE.exists():
        try:
            raw = _KEYFILE.read_bytes().strip()
            # Validate it's a proper Fernet key
            Fernet(raw)
            return Fernet(raw)
        except Exception:
            pass
    # Generate and persist a new key.
    key = Fernet.generate_key()
    _KEYFILE.write_bytes(key)
    try:
        # Make key file owner-readable only on POSIX.
        if hasattr(os, "chmod"):
            os.chmod(_KEYFILE, 0o600)
    except Exception:
        pass
    return Fernet(key)


def _vault_read() -> dict:
    """Read the encrypted vault; return {} on any error."""
    if not _VAULT_FILE.exists():
        return {}
    try:
        f = _get_fernet()
        raw = f.decrypt(_VAULT_FILE.read_bytes())
        data = json.loads(raw.decode())
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _vault_write(data: dict) -> None:
    _CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    f = _get_fernet()
    encrypted = f.encrypt(json.dumps(data).encode())
    tmp = _VAULT_FILE.with_suffix(".tmp")
    tmp.write_bytes(encrypted)
    for attempt in range(20):
        try:
            os.replace(tmp, _VAULT_FILE)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


# ── Public API ────────────────────────────────────────────────────────────────
def get_secret(key: str) -> str | None:
    """Return the secret value for *key*, or None if not stored."""
    with _lock:
        kr = _keyring()
        if kr:
            try:
                val = kr.get_password(_KEYRING_SVC, key)
                if val is not None:
                    return val
            except Exception:
                pass
        # Fall back to encrypted vault.
        vault = _vault_read()
        return vault.get(key)


def set_secret(key: str, value: str) -> None:
    """Store *value* under *key*.  Value is NEVER logged."""
    with _lock:
        kr = _keyring()
        if kr:
            try:
                kr.set_password(_KEYRING_SVC, key, value)
                # Also remove from vault if previously migrated there.
                _vault_remove(key)
                return
            except Exception:
                pass
        # Fall back to encrypted vault.
        vault = _vault_read()
        vault[key] = value
        _vault_write(vault)


def _vault_remove(key: str) -> None:
    """Remove a key from the encrypted vault (no-op if absent)."""
    if not _VAULT_FILE.exists():
        return
    vault = _vault_read()
    if key in vault:
        vault.pop(key)
        _vault_write(vault)


def delete_secret(key: str) -> None:
    """Remove *key* from wherever it is stored."""
    with _lock:
        kr = _keyring()
        if kr:
            try:
                kr.delete_password(_KEYRING_SVC, key)
            except Exception:
                pass
        _vault_remove(key)


def rotate_key() -> bool:
    """
    Re-encrypt the vault under a freshly generated Fernet key.

    Returns True on success, False if the vault is empty or on error.
    Does not touch keyring-stored secrets (they are already in the OS store).
    """
    with _lock:
        try:
            vault = _vault_read()
            if not vault:
                return True  # nothing to rotate
            # Delete the old key so _get_fernet() generates a new one.
            if _KEYFILE.exists():
                _KEYFILE.unlink()
            _vault_write(vault)
            return True
        except Exception:
            return False


# ── Migration ─────────────────────────────────────────────────────────────────
_MIGRATED_FLAG = _CONFIG_DIR / ".secrets_migrated"

# Keys to pull out of api_keys.json and place in the secrets store.
_LEGACY_SECRET_KEYS = ["gemini_api_key"]


def migrate_legacy_config() -> bool:
    """
    One-shot migration: move secret fields from config/api_keys.json into the
    secrets store, then scrub them from the JSON file.

    Safe to call multiple times – after the first successful run a marker file
    is written and subsequent calls return immediately.

    Returns True if migration ran (or was already done), False on failure.
    """
    with _lock:
        if _MIGRATED_FLAG.exists():
            return True
        api_path = _CONFIG_DIR / "api_keys.json"
        if not api_path.exists():
            _MIGRATED_FLAG.write_text("done")
            return True
        try:
            raw = api_path.read_text(encoding="utf-8")
            data = json.loads(raw)
            if not isinstance(data, dict):
                data = {}
        except Exception:
            return False

        changed = False
        for key in _LEGACY_SECRET_KEYS:
            val = data.get(key)
            if val and isinstance(val, str) and val.strip():
                set_secret(key, val.strip())
                data.pop(key)
                changed = True

        # Also migrate provider creds if stored flat.
        providers = data.get("providers")
        if isinstance(providers, dict):
            creds = providers.get("creds")
            if isinstance(creds, dict):
                for pid, cfg in list(creds.items()):
                    if not isinstance(cfg, dict):
                        continue
                    for field in ("api_key", "token", "password"):
                        val = cfg.get(field)
                        if val and isinstance(val, str) and val.strip():
                            secret_key = f"provider_cred:{pid}:{field}"
                            set_secret(secret_key, val.strip())
                            cfg.pop(field)
                            changed = True

        if changed:
            tmp = api_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(data, indent=4), encoding="utf-8")
            os.replace(tmp, api_path)

        _MIGRATED_FLAG.write_text("done")
        return True
