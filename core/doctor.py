"""Read-only system and configuration health report."""
from __future__ import annotations

import os
import shutil
import socket
import sys
from pathlib import Path


def run_doctor() -> dict:
    checks = {}
    def add(name, status, detail):
        checks[name] = {"status": status, "detail": detail}

    add("python", "pass", f"{sys.version.split()[0]} on {sys.platform}")
    try:
        import sounddevice
        add("audio", "pass", "sounddevice importable")
    except Exception as exc:
        add("audio", "fail", f"sounddevice unavailable: {exc}")
    try:
        import PyQt6
        add("gui", "pass", "PyQt6 importable")
    except Exception as exc:
        add("gui", "fail", f"PyQt6 unavailable: {exc}")
    try:
        from memory.config_manager import get_gemini_key
        add("gemini_key", "pass" if bool(get_gemini_key()) else "warn", "key present" if get_gemini_key() else "no key configured")
    except Exception as exc:
        add("gemini_key", "warn", str(exc))
    try:
        socket.create_connection(("1.1.1.1", 443), timeout=1).close()
        add("network", "pass", "outbound TCP 443 reachable")
    except Exception:
        add("network", "warn", "outbound network unavailable")
    try:
        base = Path(__file__).resolve().parent.parent
        free = shutil.disk_usage(base).free
        add("disk", "pass" if free > 1024**3 else "warn", f"{free // 1024**3} GiB free")
    except Exception as exc:
        add("disk", "warn", str(exc))
    try:
        from core.plugin_loader import discover_plugins
        plugins_dir = Path(__file__).resolve().parent.parent / "plugins"
        plugin_files = list(plugins_dir.glob("[!_]*.py"))
        plugin_packages = [p for p in plugins_dir.iterdir()
                           if p.is_dir() and not p.name.startswith("_") and (p / "plugin.py").is_file()]
        plugin_count = len(plugin_files) + len(plugin_packages)
        add("plugins", "pass", f"{plugin_count} plugin entries discovered")
    except Exception as exc:
        add("plugins", "warn", str(exc))
    return {"checks": checks, "healthy": not any(v["status"] == "fail" for v in checks.values())}
