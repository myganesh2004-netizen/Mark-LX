"""Structured rotating logs for Mark LVIII."""
from __future__ import annotations

import logging
import threading
import uuid
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sys

_lock = threading.RLock()
_session_id = uuid.uuid4().hex[:12]
_base = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
_log_dir = _base / "logs"
_log_dir.mkdir(parents=True, exist_ok=True)


def get_session_id() -> str:
    return _session_id


def get_logger(name: str) -> logging.Logger:
    with _lock:
        logger = logging.getLogger(f"jarvis.{name}")
        if getattr(logger, "_jarvis_configured", False):
            return logger
        logger.setLevel(logging.INFO)
        logger.propagate = False
        formatter = logging.Formatter(
            "%(asctime)s %(levelname)s session=%(session)s logger=%(name)s %(message)s"
        )
        class ContextFilter(logging.Filter):
            def filter(self, record):
                record.session = _session_id
                return True
        handler = RotatingFileHandler(_log_dir / "jarvis.log", maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8")
        handler.setFormatter(formatter)
        handler.addFilter(ContextFilter())
        logger.addHandler(handler)
        setattr(logger, "_jarvis_configured", True)
        return logger
