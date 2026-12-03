"""Append-only, redacted audit records."""
from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
import sys

_lock = threading.Lock()
_base = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
_path = _base / "logs" / "audit.jsonl"
_path.parent.mkdir(parents=True, exist_ok=True)


def record(tool: str, args: dict, tier: str, approver: str, result: str, verification: str = "") -> str:
    safe = json.loads(json.dumps(args, default=str))
    text = json.dumps(safe).lower()
    for key in ("password", "token", "api_key", "secret", "authorization"):
        if key in text:
            safe = {"redacted": True}
            break
    item = {
        "id": uuid.uuid4().hex,
        "time": time.time(),
        "tool": str(tool),
        "args": safe,
        "tier": str(tier),
        "approver": str(approver),
        "result": str(result),
        "verification": str(verification),
    }
    line = json.dumps(item, ensure_ascii=False)
    with _lock:
        with _path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    return item["id"]


def read(limit: int = 500) -> list[dict]:
    if not _path.exists():
        return []
    rows = _path.read_text(encoding="utf-8").splitlines()[-max(1, limit):]
    out = []
    for row in rows:
        try:
            out.append(json.loads(row))
        except Exception:
            pass
    return list(reversed(out))
