"""Global read-only kill switch shared by tools and tasks."""
from __future__ import annotations

import threading
import time

_lock = threading.RLock()
_active = False
_cancelled_at: float | None = None


def engage() -> None:
    global _active, _cancelled_at
    with _lock:
        _active = True
        _cancelled_at = time.monotonic()


def rearm() -> None:
    global _active, _cancelled_at
    with _lock:
        _active = False
        _cancelled_at = None


def is_engaged() -> bool:
    with _lock:
        return _active
