"""Agent profiles: built-in Python defaults with optional Markdown overrides.

    An agent is a role, a set of tools and a budget. Bundled profiles live here
    so the runtime does not depend on Markdown files being present. Local
    ``agents/*.md`` files can still add or override profiles.

    ---
    name: researcher
    title: Researcher
    description: One line saying what this agent is for.
    mode: research
    tools: search_web, fetch_page
    minutes: 10
    rounds: 60
    ---
    The instructions, in plain words.

`mode` is optional. Left out, the agent works in one open loop until it is done.
`research` runs it through the research method instead (core/tasks/research.py):
a plan, an investigation per sub-question with quotes checked against the pages
read, a review for gaps, and a report written only from what was recorded.

The header is read by hand — `key: value`, one per line — so profiles need no
YAML package. A file that is not valid is skipped with a reason in the log and
never stops the others loading.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{1,31}$")
MODES = ("", "agent", "research")


@dataclass
class AgentProfile:
    name: str
    title: str = ""
    description: str = ""
    tools: list[str] = field(default_factory=list)
    minutes: int = 10
    rounds: int = 40
    instructions: str = ""
    file: str = ""
    mode: str = ""


# Used only when agents/ is missing or holds nothing valid, so a broken install
# still has one agent that can do something.
FALLBACK = AgentProfile(
    name="general", title="General",
    description="Any long piece of work.",
    tools=["search_web", "fetch_page", "notes", "write_file"],
    minutes=10, rounds=40,
    instructions="Carry the task through to the end with your tools, then write a clear result.")

BUILTIN_PROFILES: dict[str, AgentProfile] = {
    "general": FALLBACK,
    "researcher": AgentProfile(
        name="researcher", title="Researcher",
        description="Research a question with sourced findings and a cited report.",
        tools=["search_web", "fetch_page", "notes", "write_file"],
        minutes=10, rounds=60, mode="research",
        instructions="Investigate the question from reliable sources. Read sources in full, record evidence and links in notes, check quotes, and write a concise cited report."),
    "developer_analyst": AgentProfile(
        name="developer_analyst", title="Developer Analyst",
        description="Inspect code and explain project structure or behavior.",
        tools=["file_processor", "notes", "write_file"], minutes=15, rounds=50,
        instructions="Analyze only the files provided in this task. Explain findings with file names and evidence. Do not run code or change the original project."),
    "developer_debugger": AgentProfile(
        name="developer_debugger", title="Developer Debugger",
        description="Trace a reported software issue and recommend a fix.",
        tools=["file_processor", "notes", "write_file"], minutes=15, rounds=50,
        instructions="Inspect the supplied project files, trace the likely fault, and prepare a minimal fix or patch for review. Do not execute code or alter the original project."),
    "code_reviewer": AgentProfile(
        name="code_reviewer", title="Code Reviewer",
        description="Review supplied code for correctness and security issues.",
        tools=["file_processor", "notes", "write_file"], minutes=15, rounds=50,
        instructions="Review the supplied files. Report actionable findings first with severity, location, impact, and a suggested fix. Do not make changes to the original project."),
    "test_planner": AgentProfile(
        name="test_planner", title="Test Planner",
        description="Design a practical, risk-based verification plan.",
        tools=["file_processor", "notes", "write_file"], minutes=10, rounds=40,
        instructions="Inspect the supplied project and produce a test plan covering core behavior, edge cases, and safe isolation of destructive actions. Do not run tests or alter the original project."),
    "coder": AgentProfile(
        name="coder", title="Coder",
        description="Prepare code changes within a task workspace for review.",
        tools=["file_processor", "notes", "write_file"], minutes=20, rounds=60,
        instructions="Work only in this task's copied files and output folder. Make focused changes, explain them, and never execute code or change the original project."),
    "daily_digest": AgentProfile(
        name="daily_digest", title="Daily Digest",
        description="Summarize recent information from requested public sources.",
        tools=["search_web", "fetch_page", "notes", "write_file"], minutes=10, rounds=40,
        instructions="Gather current information from public sources, distinguish facts from inference, and write a short digest with links."),
    "file_cleaner": AgentProfile(
        name="file_cleaner", title="File Organizer",
        description="Analyze a provided file list and propose a safe organization plan.",
        tools=["file_processor", "notes", "write_file"], minutes=10, rounds=35,
        instructions="Review the supplied file inventory and suggest reversible organization steps. Do not delete, move, or rename original files."),
    "inbox_triage": AgentProfile(
        name="inbox_triage", title="Inbox Triage",
        description="Categorize user-provided message exports and identify follow-ups.",
        tools=["file_processor", "notes", "write_file"], minutes=10, rounds=35,
        instructions="Work only with the user-provided export. Categorize items, identify deadlines and requested replies, and draft suggestions without sending anything."),
    "study_buddy": AgentProfile(
        name="study_buddy", title="Study Buddy",
        description="Explain material and create learning exercises.",
        tools=["search_web", "fetch_page", "notes", "write_file"], minutes=15, rounds=45,
        instructions="Teach accurately and at the user's level. Use reliable sources when needed, explain difficult terms, and create practice questions with answers."),
    "sysadmin": AgentProfile(
        name="sysadmin", title="System Analyst",
        description="Analyze supplied system diagnostics and suggest safe next steps.",
        tools=["file_processor", "notes", "write_file"], minutes=10, rounds=35,
        instructions="Analyze only diagnostic files explicitly supplied for this task. Recommend reversible steps first. Do not run commands, change settings, or disable security controls."),
}


def parse(text: str, file: str = "") -> AgentProfile:
    """Raises ValueError with a readable reason."""
    text = text.lstrip("﻿")
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, re.S)
    if not m:
        raise ValueError("no header — a profile starts with a --- block")
    head, body = m.group(1), m.group(2).strip()
    meta: dict[str, str] = {}
    for line in head.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        if not sep:
            raise ValueError(f"header line is not 'key: value': {line.strip()!r}")
        meta[key.strip().lower()] = value.strip()

    name = meta.get("name", "").lower()
    if not _NAME_RE.match(name):
        raise ValueError("name must be 2-32 lowercase letters, digits, - or _")
    tools = [t.strip() for t in re.split(r"[,\s]+", meta.get("tools", "")) if t.strip()]
    if not tools:
        raise ValueError("tools is empty — an agent with no tools can only guess")
    if not body:
        raise ValueError("no instructions under the header")
    mode = meta.get("mode", "").lower()
    if mode not in MODES:
        raise ValueError(f"mode must be one of: {', '.join(m for m in MODES if m)}")

    def _int(key, default, lo, hi):
        try:
            return max(lo, min(hi, int(meta.get(key, default))))
        except (TypeError, ValueError):
            raise ValueError(f"{key} must be a whole number") from None

    return AgentProfile(name=name, title=meta.get("title") or name.title(),
                        description=meta.get("description", ""), tools=tools,
                        minutes=_int("minutes", 10, 1, 720), rounds=_int("rounds", 40, 1, 1000),
                        instructions=body, file=file, mode="" if mode == "agent" else mode)


def load(dirs, log=print) -> dict[str, AgentProfile]:
    """Return built-ins plus valid local overrides; later profiles win."""
    out: dict[str, AgentProfile] = dict(BUILTIN_PROFILES)
    for d in dirs:
        d = Path(d)
        if not d.is_dir():
            continue
        for path in sorted(d.glob("*.md")):
            if path.name.startswith(("_", ".")) or path.name.lower() == "readme.md":
                continue
            try:
                prof = parse(path.read_text(encoding="utf-8"), path.name)
            except Exception as e:
                log(f"[Tasks] agent profile {path.name} skipped — {e}")
                continue
            out[prof.name] = prof
    return out
