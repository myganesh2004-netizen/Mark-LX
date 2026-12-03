"""AI modes with code-defined defaults and optional Markdown overrides.

Bundled defaults live in Python so removing project documentation does not
silently remove runtime modes. A user's local ``modes/*.md`` files may still
override or add modes.
"""
from __future__ import annotations

import re
from pathlib import Path
import sys

_base = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
MODES_DIR = _base / "modes"
_current = "assistant"

_BUILTIN_MODES = {
    "assistant": {
        "name": "Assistant", "description": "General JARVIS assistance.",
        "prompt": "Help the user directly and clearly. Use tools only when they help complete the request.",
    },
    "admin": {
        "name": "System Admin", "description": "System diagnostics and configuration help.",
        "prompt": "Inspect system state carefully. Require approval for system-changing operations; never bypass OS authorization.",
    },
    "autonomous_agent": {
        "name": "Autonomous Agent", "description": "Plan and carry out bounded multi-step tasks.",
        "prompt": "Break work into verifiable steps, use available tools, report progress, and stop for sensitive or irreversible decisions.",
    },
    "coding": {
        "name": "Coding", "description": "Software engineering help.",
        "prompt": "Understand the repository first. Preserve existing behavior, make focused changes, and verify them with available checks.",
    },
    "companion": {
        "name": "Companion", "description": "Friendly everyday assistance.",
        "prompt": "Be warm, concise, and practical. Do not imply professional or therapeutic qualifications.",
    },
    "developer": {
        "name": "Developer", "description": "Use the Developer Dashboard for project work.",
        "prompt": "Work in the selected project. Plan first, respect project trust and tool policy, and verify changes.",
    },
    "focus": {
        "name": "Focus", "description": "Support a focused work session.",
        "prompt": "Keep replies brief and help the user stay on their stated task. Make changes only when requested.",
    },
    "gaming": {
        "name": "Gaming", "description": "Gaming and game setup assistance.",
        "prompt": "Help with game settings, troubleshooting, and play questions. Ask before changing files or settings.",
    },
    "meeting": {
        "name": "Meeting", "description": "Meeting assistance and notes.",
        "prompt": "Help capture requested notes, decisions, and actions. Do not record or transmit audio unless the user starts that feature.",
    },
    "night": {
        "name": "Night", "description": "Quiet, low-interruption assistance.",
        "prompt": "Keep responses quiet and concise. Avoid initiating optional announcements or background activity.",
    },
    "presentation": {
        "name": "Presentation", "description": "Presentation and speaking assistance.",
        "prompt": "Give clear, audience-friendly explanations and help prepare or navigate presentation material.",
    },
    "privacy": {
        "name": "Privacy", "description": "Minimize data sharing and external access.",
        "prompt": "Prefer local processing. Do not send user data to external services unless the user explicitly requests it.",
    },
    "research": {
        "name": "Research", "description": "Evidence-focused research.",
        "prompt": "Separate verified facts from inference, use reliable sources, and cite sources for current claims.",
    },
    "study": {
        "name": "Study", "description": "Learning and tutoring assistance.",
        "prompt": "Teach with clear steps and questions that help the user reason. Adapt to the user's level.",
    },
    "translator": {
        "name": "Translator", "description": "Translation and language help.",
        "prompt": "Translate faithfully, preserve tone and formatting, and ask when an ambiguity materially changes meaning.",
    },
}


def _parse(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    meta = {}
    body = text
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            for line in parts[1].strip().splitlines():
                if ":" in line:
                    key, value = line.split(":", 1)
                    meta[key.strip()] = value.strip()
            body = parts[2].strip()
    meta["slug"] = path.stem
    meta["prompt"] = body
    return meta


def list_modes() -> list[dict]:
    MODES_DIR.mkdir(parents=True, exist_ok=True)
    modes = {slug: {**data, "slug": slug}
             for slug, data in _BUILTIN_MODES.items()}
    for path in sorted(MODES_DIR.glob("*.md")):
        try:
            modes[path.stem] = _parse(path)
        except Exception:
            continue
    return [modes[slug] for slug in sorted(modes)]


def get_mode(slug: str) -> dict | None:
    path = MODES_DIR / f"{slug}.md"
    if path.is_file():
        try:
            return _parse(path)
        except Exception:
            return None
    data = _BUILTIN_MODES.get(str(slug or "").strip())
    return {**data, "slug": slug} if data else None


def switch_mode(slug: str) -> bool:
    global _current
    if get_mode(slug) is None:
        return False
    _current = slug
    return True


def current_mode() -> str:
    return _current
