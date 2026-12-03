"""Local Android Debug Bridge transport and phone controls."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

_selected_serial = ""


def _adb_path() -> str:
    found = shutil.which("adb")
    if found:
        return found
    roots = []
    for key in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        if os.environ.get(key):
            roots.append(Path(os.environ[key]))
    local = os.environ.get("LOCALAPPDATA")
    if local:
        roots.append(Path(local) / "Android" / "Sdk")
    roots.append(Path.home() / "Android" / "Sdk")
    for root in roots:
        candidate = root / "platform-tools" / ("adb.exe" if os.name == "nt" else "adb")
        if candidate.is_file():
            return str(candidate)
    raise RuntimeError("ADB was not found. Install Android SDK Platform-Tools or add adb to PATH.")


def _run(args: list[str], *, timeout: float = 8.0, binary: bool = False):
    command = [_adb_path(), *args]
    result = subprocess.run(command, capture_output=True, timeout=timeout, check=False)
    stdout = result.stdout if binary else result.stdout.decode("utf-8", "replace").strip()
    stderr = result.stderr.decode("utf-8", "replace").strip()
    if result.returncode:
        raise RuntimeError(stderr or (stdout if isinstance(stdout, str) else "ADB command failed"))
    return stdout, stderr


def devices() -> list[dict[str, str]]:
    output, _ = _run(["devices", "-l"])
    found = []
    for line in output.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 2:
            continue
        found.append({"serial": parts[0], "state": parts[1], "details": " ".join(parts[2:])})
    return found


def _device(device_id: str = "", transport: str = "any") -> str:
    if not device_id and transport == "any" and _selected_serial:
        device_id = _selected_serial
    candidates = [d for d in devices() if d["state"] == "device"]
    if device_id:
        match = next((d for d in candidates if d["serial"] == device_id), None)
        if not match:
            raise RuntimeError(f"ADB device '{device_id}' is not authorized and connected.")
        if transport == "usb" and "usb:" not in match["details"]:
            raise RuntimeError(f"ADB device '{device_id}' is connected over Wi-Fi, not USB.")
        return match["serial"]
    if transport == "usb":
        candidates = [d for d in candidates if "usb:" in d["details"]]
    if len(candidates) == 1:
        return candidates[0]["serial"]
    if not candidates:
        pending = [d for d in devices() if d["state"] == "unauthorized"]
        if pending:
            raise RuntimeError("Unlock the phone and accept its 'Allow USB debugging' prompt.")
        raise RuntimeError("No authorized ADB phone is connected. Enable USB debugging, or pair ADB over Wi-Fi.")
    choices = ", ".join(d["serial"] for d in candidates)
    raise RuntimeError(f"More than one ADB device is connected ({choices}); provide device_id.")


def execute(action: str, params: dict) -> tuple[str, bytes | None]:
    global _selected_serial
    device_id = str(params.get("device_id", "")).strip()[:128]
    if action == "adb_status":
        found = devices()
        if not found:
            return "ADB is ready; no Android devices are currently connected.", None
        return "ADB devices: " + "; ".join(
            f"{d['serial']} ({d['state']}{', ' + d['details'] if d['details'] else ''})" for d in found
        ), None

    if action == "adb_connect_usb":
        serial = _device(device_id, "usb")
        _run(["-s", serial, "get-state"])
        _selected_serial = serial
        return f"USB ADB connected to {serial}. Phone screen and control commands are ready.", None

    if action in ("adb_pair_wifi", "adb_connect_wifi"):
        host = str(params.get("host", "")).strip()
        if not host or not re.fullmatch(r"[A-Za-z0-9.:-]{1,255}", host):
            raise RuntimeError("Provide the phone IP address shown in Android Wireless debugging.")
        port = int(params.get("port", 0))
        if not 1 <= port <= 65535:
            raise RuntimeError("Provide the port shown on the Android Wireless debugging screen.")
        address = f"{host}:{port}"
        if action == "adb_pair_wifi":
            code = str(params.get("pairing_code", "")).strip()
            if not re.fullmatch(r"\d{6}", code):
                raise RuntimeError("Provide the six-digit pairing code shown by Android.")
            output, _ = _run(["pair", address, code], timeout=15)
            if "success" not in output.lower():
                raise RuntimeError(output or "ADB Wi-Fi pairing did not succeed.")
            return f"Wireless ADB paired with {address}. Now use adb_connect_wifi with the separate IP address and port shown by Android.", None
        output, _ = _run(["connect", address], timeout=10)
        if "connected to" not in output.lower() and "already connected" not in output.lower():
            raise RuntimeError(output or "ADB Wi-Fi connection failed.")
        _selected_serial = address
        return f"Wireless ADB connected to {address}.", None

    if action == "adb_disconnect":
        target = device_id or _selected_serial
        if target and ":" in target:
            output, _ = _run(["disconnect", target])
            if _selected_serial == target:
                _selected_serial = ""
            return output or f"Disconnected wireless ADB device {target}.", None
        _selected_serial = ""
        return "USB ADB stays connected while the cable is plugged in. Unplug it to disconnect.", None

    serial = _device(device_id)
    prefix = ["-s", serial, "shell"]
    if action == "adb_screenshot":
        image, _ = _run(["-s", serial, "exec-out", "screencap", "-p"], timeout=8, binary=True)
        if not image or not image.startswith(b"\x89PNG\r\n\x1a\n"):
            raise RuntimeError("ADB did not return a valid phone screenshot.")
        return f"Captured the screen from {serial}.", image
    if action == "adb_tap":
        x, y = int(params["x"]), int(params["y"])
        if not (0 <= x <= 10000 and 0 <= y <= 10000):
            raise RuntimeError("Tap coordinates must be between 0 and 10000 pixels.")
        _run([*prefix, "input", "tap", str(x), str(y)])
        return f"Tapped the phone at {x}, {y}.", None
    if action == "adb_swipe":
        coords = [int(params[k]) for k in ("x", "y", "x2", "y2")]
        if any(v < 0 or v > 10000 for v in coords):
            raise RuntimeError("Swipe coordinates must be between 0 and 10000 pixels.")
        duration = max(100, min(1500, int(params.get("duration_ms", 400))))
        _run([*prefix, "input", "swipe", *(str(v) for v in coords), str(duration)])
        return "Swiped on the phone.", None
    if action == "adb_type_text":
        text = str(params.get("text", ""))[:500]
        if not text:
            raise RuntimeError("Provide text to type on the phone.")
        # Android input text accepts spaces as %s; quote input stays a single argv value.
        encoded = text.replace("\r", " ").replace("\n", " ").replace(" ", "%s")
        _run([*prefix, "input", "text", encoded])
        return "Typed text on the phone.", None
    if action == "adb_key":
        key = str(params.get("key", "")).strip().upper()
        if key not in {"BACK", "HOME", "ENTER", "POWER", "APP_SWITCH", "DPAD_UP", "DPAD_DOWN", "DPAD_LEFT", "DPAD_RIGHT"}:
            raise RuntimeError("Supported ADB keys: BACK, HOME, ENTER, POWER, APP_SWITCH, DPAD_UP/DOWN/LEFT/RIGHT.")
        _run([*prefix, "input", "keyevent", f"KEYCODE_{key}"])
        return f"Sent {key} to the phone.", None
    if action == "adb_open_app":
        package = str(params.get("app_name", "")).strip()[:180]
        if not re.fullmatch(r"[A-Za-z0-9_.]+", package):
            raise RuntimeError("Provide an Android app package name, for example com.android.settings.")
        _run([*prefix, "monkey", "-p", package, "-c", "android.intent.category.LAUNCHER", "1"])
        return f"Opened {package} on the phone.", None
    raise RuntimeError("Unsupported ADB phone action.")
