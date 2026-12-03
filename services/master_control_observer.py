"""Transient, change-aware screen observation for Master Control.

Frames are encoded in memory for the live HUD preview. This service never
writes screenshots, invokes a vision model, or observes without an active
``screen_observe`` session permission.
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import platform
import threading
import time
from datetime import datetime, timezone
from typing import Callable

from core.master_control import session as master_session


MIN_INTERVAL_S = 0.25
MAX_INTERVAL_S = 10.0
DEFAULT_INTERVAL_S = 0.8
MAX_EXCLUSIONS = 32


class ScreenObserver:
    def __init__(self, *, session=master_session,
                 interval_s: float = DEFAULT_INTERVAL_S,
                 on_frame: Callable[[dict], None] | None = None,
                 capture_fn: Callable | None = None,
                 foreground_fn: Callable | None = None,
                 inspect_fn: Callable | None = None,
                 platform_name: str | None = None,
                 monotonic: Callable[[], float] = time.monotonic):
        self._session = session
        self._interval = self._clamp_interval(interval_s)
        self._on_frame = on_frame
        self._capture_fn = capture_fn
        self._foreground_fn = foreground_fn
        self._inspect_fn = inspect_fn
        self._platform_name = platform_name or platform.system()
        self._clock = monotonic
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._refresh_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._state = "STOPPED"
        self._error = ""
        self._excluded: tuple[str, ...] = ()
        self._last_digest = ""
        self._last_window = ""
        self._last_excluded = False
        self._latest: dict = {}

    @staticmethod
    def _clamp_interval(value: float) -> float:
        try:
            return min(MAX_INTERVAL_S, max(MIN_INTERVAL_S, float(value)))
        except (TypeError, ValueError):
            return DEFAULT_INTERVAL_S

    def set_interval(self, seconds: float) -> float:
        value = self._clamp_interval(seconds)
        with self._lock:
            self._interval = value
        return value

    def set_exclusions(self, patterns) -> tuple[str, ...]:
        clean = []
        seen = set()
        for raw in list(patterns or [])[:MAX_EXCLUSIONS]:
            value = " ".join(str(raw or "").split())[:120]
            key = value.casefold()
            if value and key not in seen:
                clean.append(value)
                seen.add(key)
        with self._lock:
            self._excluded = tuple(clean)
            self._last_excluded = False
        return tuple(clean)

    def start(self) -> tuple[bool, str]:
        if self._platform_name != "Windows":
            return False, "Master Control screen observation is currently supported on Windows only."
        if not self._session.authorize("screen_observe", touch=False):
            return False, "An active session with screen-observation permission is required."
        try:
            self._resolve_backends()
        except Exception as exc:
            return False, str(exc)
        with self._lock:
            if self._thread and self._thread.is_alive():
                self._pause_event.clear()
                self._state = "LIVE"
                self._error = ""
                return True, "Screen observation resumed."
            self._stop_event.clear()
            self._pause_event.clear()
            self._refresh_event.clear()
            self._wake_event.clear()
            self._error = ""
            self._state = "LIVE"
            self._last_digest = ""
            self._last_window = ""
            self._last_excluded = False
            self._thread = threading.Thread(
                target=self._run, name="jarvis-master-control-vision", daemon=True)
            thread = self._thread
        thread.start()
        self._emit_state("LIVE")
        return True, "Live screen observation started."

    def pause(self) -> tuple[bool, str]:
        with self._lock:
            if self._state != "LIVE":
                return False, f"Screen observation is {self._state.lower()}."
            self._pause_event.set()
            self._wake_event.set()
            self._state = "PAUSED"
        self._emit_state("PAUSED")
        return True, "Screen observation paused."

    def resume(self) -> tuple[bool, str]:
        if not self._session.authorize("screen_observe", touch=False):
            return False, "An active session with screen-observation permission is required."
        with self._lock:
            running = bool(self._thread and self._thread.is_alive())
            paused = self._state == "PAUSED"
            if running and paused:
                self._pause_event.clear()
                self._wake_event.set()
                self._state = "LIVE"
                self._error = ""
        if running and paused:
            self._emit_state("LIVE")
            return True, "Screen observation resumed."
        return self.start()

    def stop(self, reason: str = "stopped", *, join_timeout: float = 1.5) -> tuple[bool, str]:
        with self._lock:
            thread = self._thread
            was_running = bool(thread and thread.is_alive())
            self._stop_event.set()
            self._wake_event.set()
            self._pause_event.clear()
            self._state = "STOPPED"
            self._error = "" if reason == "stopped" else str(reason)[:160]
        if thread and thread is not threading.current_thread():
            thread.join(max(0.0, float(join_timeout)))
        self._emit_state("STOPPED")
        return was_running, "Screen observation stopped."

    def request_refresh(self) -> bool:
        with self._lock:
            if self._state != "LIVE":
                return False
            self._refresh_event.set()
            self._wake_event.set()
            return True

    def status(self) -> dict:
        with self._lock:
            latest = dict(self._latest)
            return {
                "state": self._state,
                "interval_s": self._interval,
                "excluded_windows": list(self._excluded),
                "last_error": self._error,
                "latest": latest,
                "thread_alive": bool(self._thread and self._thread.is_alive()),
            }

    def _resolve_backends(self) -> None:
        if self._capture_fn is None:
            missing = [name for name in ("mss", "PIL")
                       if importlib.util.find_spec(name) is None]
            if missing:
                raise RuntimeError("Screen capture dependencies are missing: " + ", ".join(missing))
            from core import screenview
            self._capture_fn = screenview.capture
        if self._foreground_fn is None:
            from core.screenview import foreground_info
            self._foreground_fn = foreground_info
        if self._inspect_fn is None:
            from core.screenview import look
            self._inspect_fn = lambda: look(budget_s=0.6, allow_ocr=False)

    def _run(self) -> None:
        while not self._stop_event.is_set():
            if self._pause_event.is_set():
                self._stop_event.wait(0.1)
                continue
            if not self._session.authorize("screen_observe", touch=False):
                with self._lock:
                    self._state = "STOPPED"
                    self._error = "session ended or screen-observation permission was revoked"
                self._emit_state("STOPPED")
                return
            self._wake_event.clear()
            started = self._clock()
            try:
                self._capture_once()
            except Exception as exc:
                with self._lock:
                    self._error = f"{type(exc).__name__}: {str(exc)[:240]}"
                    self._state = "ERROR"
                self._emit_state("ERROR")
                if self._stop_event.wait(min(self._interval, 1.0)):
                    break
                if self._session.authorize("screen_observe", touch=False):
                    with self._lock:
                        self._state = "LIVE"
                    self._emit_state("LIVE")
            elapsed = self._clock() - started
            with self._lock:
                delay = max(0.0, self._interval - elapsed)
            self._refresh_event.clear()
            self._wake_event.wait(delay)

    def _capture_once(self) -> dict:
        if not self._session.authorize("screen_observe", touch=False):
            raise PermissionError("screen-observation session permission is not active")
        foreground = dict(self._foreground_fn() or {})
        app = str(foreground.get("app") or "")[:160]
        title = str(foreground.get("title") or "")[:240]
        window_key = (app + "\0" + title).casefold()
        with self._lock:
            excluded = tuple(self._excluded)
        match = next((pattern for pattern in excluded
                      if pattern.casefold() in app.casefold()
                      or pattern.casefold() in title.casefold()), "")
        now = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        if match:
            with self._lock:
                changed = not self._last_excluded or window_key != self._last_window
                self._last_excluded = True
                self._last_window = window_key
                self._last_digest = ""
                metadata = {
                    "observing": True, "excluded": True,
                    "excluded_pattern": match, "app": app, "title": title,
                    "pid": int(foreground.get("pid") or 0),
                    "captured_at": now, "changed": changed,
                    "digest": "", "screen_size": None,
                    "ui_source": "not inspected", "element_count": 0,
                }
                self._latest = metadata
            if not self._session.authorize("screen_observe", touch=False):
                return {}
            self._publish(metadata, b"" if changed else None)
            return metadata

        image, monitor, scale = self._capture_fn()
        # A pause, exit, timeout or revocation can happen during a slow capture.
        # Discard that frame before inspection, encoding, or UI publication.
        if not self._session.authorize("screen_observe", touch=False):
            return {}
        digest = _image_digest(image)
        with self._lock:
            changed = (digest != self._last_digest or window_key != self._last_window
                       or self._last_excluded or self._refresh_event.is_set())
            self._last_digest = digest
            self._last_window = window_key
            self._last_excluded = False
        ui_source, element_count, degraded, reason = "not inspected", 0, True, ""
        if changed:
            try:
                view = self._inspect_fn()
                ui_source = str(getattr(view, "source", "none") or "none")[:40]
                element_count = len(getattr(view, "elements", ()) or ())
                degraded = bool(getattr(view, "degraded", True))
                reason = str(getattr(view, "reason", "") or "")[:240]
            except Exception as exc:
                reason = f"UI inspection unavailable: {type(exc).__name__}"
        if not self._session.authorize("screen_observe", touch=False):
            return {}
        metadata = {
            "observing": True, "excluded": False,
            "app": app, "title": title,
            "pid": int(foreground.get("pid") or 0),
            "captured_at": now, "changed": changed,
            "digest": digest,
            "screen_size": [int(image.width), int(image.height)],
            "monitor": {k: int(v) for k, v in dict(monitor or {}).items()
                        if isinstance(v, (int, float))},
            "pixels_per_mouse_unit": float(scale or 1.0),
            "ui_source": ui_source, "element_count": element_count,
            "degraded": degraded, "reason": reason,
        }
        with self._lock:
            self._latest = metadata
        frame = _encode_preview(image) if changed else None
        self._publish(metadata, frame)
        return metadata

    def _publish(self, metadata: dict, frame_bytes: bytes | None) -> None:
        payload = dict(metadata)
        payload["frame_bytes"] = frame_bytes
        callback = self._on_frame
        if callback:
            try:
                callback(payload)
            except Exception:
                pass
        try:
            from core.events import emit
            emit("master_control.observation", {
                "observing": bool(metadata.get("observing")),
                "excluded": bool(metadata.get("excluded")),
                "changed": bool(metadata.get("changed")),
                "captured_at": metadata.get("captured_at", ""),
            })
        except Exception:
            pass

    def _emit_state(self, state: str) -> None:
        try:
            from core.events import emit
            emit("master_control.observer_state", {
                "state": state, "error": self._error,
                "interval_s": self._interval,
            })
        except Exception:
            pass


def _image_digest(image) -> str:
    from PIL import Image
    width, height = image.size
    sample_w = 64
    sample_h = max(1, round(sample_w * height / max(1, width)))
    thumb = image.resize((sample_w, sample_h), Image.Resampling.BILINEAR).convert("L")
    return hashlib.blake2s(thumb.tobytes(), digest_size=12).hexdigest()


def _encode_preview(image, *, max_size: tuple[int, int] = (1024, 768)) -> bytes:
    from PIL import Image
    preview = image.copy()
    preview.thumbnail(max_size, Image.Resampling.LANCZOS)
    stream = io.BytesIO()
    preview.save(stream, format="JPEG", quality=76, optimize=True)
    return stream.getvalue()


observer = ScreenObserver()
