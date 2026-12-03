"""Project-scoped allow/ask/deny rules for Developer Mode tools."""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

RULES = {
    "dev_agent.improve": ("allow", "Approved plan and project trust are still required."),
    "dev_agent.build": ("allow", "Approved plan and project trust are still required."),
    "code_helper.write": ("allow", "Approved plan and project trust are still required."),
    "code_helper.edit": ("allow", "Approved plan and project trust are still required."),
    "code_helper.build": ("allow", "Approved plan and project trust are still required."),
    "code_helper.optimize": ("allow", "Approved plan and project trust are still required."),
    "code_helper.explain": ("allow", "Read the selected project file."),
    "code_helper.screen_debug": ("ask", "Ask before applying screenshot-guided code changes."),
    "code_helper.run": ("ask", "Ask before running a project file."),
    "project.run": ("ask", "Every project run still requires its exact command approval."),
    "project.test": ("ask", "Ask before executing project tests or importing project code."),
    "project.format": ("ask", "Ask before a formatter writes project files."),
    "file.delete": ("ask", "Confirm before deleting a project file."),
    "file.create": ("allow", "Create a file inside the selected project."),
    "file.rename": ("allow", "Rename a file inside the selected project."),
    "dependency.install": ("deny", "Dependency installs are blocked in Developer Mode by default."),
    "network.web_search": ("ask", "Ask before sending project context to web search."),
    "network.command": ("ask", "Ask before running a command with network access."),
}
_MODES = {"allow", "ask", "deny"}
_TOOL_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,79}$")


def _root(project: str | Path) -> Path:
    root = Path(project).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("project root must be a folder")
    return root


def _path(project: str | Path) -> Path:
    root = _root(project)
    directory = root / ".jarvis"
    resolved = directory.resolve()
    if resolved != root and root not in resolved.parents:
        raise ValueError("Developer Mode policy path escapes the project")
    return resolved / "tool_policy.json"


def get_policy(project: str | Path) -> dict[str, str]:
    policies = {name: rule[0] for name, rule in RULES.items()}
    path = _path(project)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        stored = payload.get("tools", {}) if isinstance(payload, dict) else {}
        if isinstance(stored, dict):
            for tool, mode in stored.items():
                if _TOOL_RE.fullmatch(str(tool)) and mode in _MODES:
                    policies[str(tool)] = mode
    except (OSError, ValueError, TypeError):
        pass
    return policies


def get_rule(project: str | Path, tool: str) -> str:
    return get_policy(project).get(str(tool), "ask")


def set_rule(project: str | Path, tool: str, mode: str) -> None:
    name, decision = str(tool).strip(), str(mode).strip().lower()
    if not _TOOL_RE.fullmatch(name):
        raise ValueError("invalid tool name")
    if decision not in _MODES:
        raise ValueError("tool policy must be allow, ask, or deny")
    path = _path(project)
    current = get_policy(project)
    current[name] = decision
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".tool_policy.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump({"version": 1, "tools": current}, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def authorize(project: str | Path, tool: str, risk: str, description: str,
              player=None) -> bool:
    """Apply the project rule. Ask delegates to the app's interactive approval bridge."""
    try:
        decision = get_rule(project, tool)
        if decision == "deny":
            return False
        if decision == "allow":
            return True
        from core.approval import request_approval
        return bool(request_approval(str(tool), str(risk), str(description),
                                     player=player, force_prompt=True))
    except Exception:
        return False
