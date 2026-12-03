"""Simple task-cost model router using existing model ladder as fallback."""
from __future__ import annotations

from core.models import load


def choose(task: str, prompt: str = "") -> list[str]:
    text = f"{task} {prompt}".lower()
    if any(word in text for word in ("vision", "image", "screen", "see")):
        key = "vision"
    elif any(word in text for word in ("search", "research", "news", "web")):
        key = "search"
    elif any(word in text for word in ("code", "debug", "architecture", "plan")):
        key = "smart"
    else:
        key = "fast"
    models = load()
    rung = models.get(key)
    return [str(x) for x in rung] if isinstance(rung, list) else [str(rung)]
