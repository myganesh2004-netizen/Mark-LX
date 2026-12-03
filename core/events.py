"""Small thread-safe event bus."""
from __future__ import annotations

import threading
import time
from collections import deque

_lock = threading.RLock()
_listeners: dict[str, list] = {}
_feed = deque(maxlen=500)


def subscribe(event_type: str, callback) -> None:
    with _lock:
        _listeners.setdefault(event_type, []).append(callback)


def emit(event_type: str, data: dict | None = None) -> None:
    item = {"time": time.time(), "type": event_type, "data": data or {}}
    with _lock:
        _feed.appendleft(item)
        callbacks = list(_listeners.get(event_type, []))
        callbacks += list(_listeners.get("*", []))
    for callback in callbacks:
        try:
            callback(item)
        except Exception:
            pass


def feed(limit: int = 100) -> list[dict]:
    with _lock:
        return list(list(_feed)[:max(1, limit)])
