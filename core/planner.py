"""Lightweight plan/execute/verify loop for tool-based multi-step work."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class PlanStep:
    name: str
    action: str
    verified: bool = False


def build_plan(goals: list[str]) -> list[PlanStep]:
    return [PlanStep(name=goal, action=goal) for goal in goals]


def verify_step(step: PlanStep, checker) -> bool:
    try:
        step.verified = bool(checker(step))
    except Exception:
        step.verified = False
    return step.verified
