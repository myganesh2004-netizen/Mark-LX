"""Shared normalization for action and plugin tool metadata."""
from typing import Optional


def opt_upper(value, allowed: tuple[str, ...]) -> Optional[str]:
    normalized = str(value or "").strip().upper()
    return normalized if normalized in allowed else None


def opt_tier(value) -> Optional[str]:
    """Return a declared tool tier, or None when it is absent or invalid."""
    normalized = str(value or "").strip().lower()
    return normalized if normalized in ("core", "extra") else None


def opt_text(value) -> Optional[str]:
    normalized = str(value or "").strip()
    return normalized or None
