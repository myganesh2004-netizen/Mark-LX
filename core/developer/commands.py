"""Project-local Markdown slash commands for the Developer Dashboard.

Commands are prompt templates only. They never execute code directly; any
agent file writes, tests, or process runs still pass their normal gates.
"""
from __future__ import annotations

import re
from pathlib import Path


_SLUG = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")
_MAX_COMMANDS = 50
_MAX_BYTES = 16_000


def _command_dir(project: str | Path) -> Path:
    root = Path(project).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Project root must be a directory")
    directory = root / ".jarvis" / "commands"
    resolved = directory.resolve(strict=False)
    resolved.relative_to(root)
    return resolved


def _parse(path: Path, root: Path) -> dict:
    if path.is_symlink() or path.suffix.lower() != ".md":
        raise ValueError("Command must be a regular Markdown file")
    resolved = path.resolve(strict=True)
    resolved.relative_to(root)
    if resolved.stat().st_size > _MAX_BYTES:
        raise ValueError("Command is larger than 16 KB")
    slug = path.stem
    if not _SLUG.fullmatch(slug):
        raise ValueError("Command filename must use a-z, 0-9, underscore, or hyphen")
    text = resolved.read_text(encoding="utf-8-sig")
    if not text.startswith("---\n"):
        raise ValueError("Command needs a YAML-style header between --- lines")
    _, header, body = text.split("---", 2)
    if not body.lstrip().startswith("\n"):
        body = "\n" + body
    fields = {}
    for line in header.splitlines():
        if not line.strip():
            continue
        key, separator, value = line.partition(":")
        if not separator or key.strip() not in {"title", "effects"}:
            raise ValueError("Only title and effects are supported in the command header")
        fields[key.strip()] = value.strip()
    title = fields.get("title", "")
    effects = fields.get("effects", "")
    prompt = body.strip()
    if not title or len(title) > 80 or not effects or not prompt:
        raise ValueError("Command requires title, effects, and a prompt body")
    if len(prompt) > 12_000:
        raise ValueError("Command prompt is larger than 12 KB")
    return {"name": slug, "title": title, "effects": effects,
            "prompt": prompt, "path": str(resolved)}


def list_commands(project: str | Path) -> list[dict]:
    directory = _command_dir(project)
    if not directory.exists():
        return []
    commands = []
    for path in sorted(directory.glob("*.md"), key=lambda item: item.name.casefold()):
        if len(commands) >= _MAX_COMMANDS:
            break
        try:
            commands.append(_parse(path, directory.parent.parent))
        except (OSError, ValueError, UnicodeError):
            continue
    return commands


def get_command(project: str | Path, name: str) -> dict | None:
    slug = str(name or "").strip().lstrip("/")
    if not _SLUG.fullmatch(slug):
        return None
    directory = _command_dir(project)
    path = directory / f"{slug}.md"
    if not path.exists():
        return None
    return _parse(path, directory.parent.parent)


def render_prompt(command: dict, user_input: str = "") -> str:
    """Render only the explicit input slot; no other template syntax expands."""
    prompt = str(command["prompt"])
    if "{{input}}" not in prompt and user_input.strip():
        prompt += "\n\nUser request: {{input}}"
    return prompt.replace("{{input}}", str(user_input).strip())
