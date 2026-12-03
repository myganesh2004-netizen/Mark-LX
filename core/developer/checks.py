"""Explicit local code-check presets; commands are suggestions, never auto-run."""
from __future__ import annotations

import os
import shlex
import subprocess
from pathlib import Path


_MODULES = {
    "lint": ("ruff", "check", "."),
    "format": ("ruff", "format", "."),
    "typecheck": ("mypy", "."),
}


def command_for(project: str | Path, kind: str) -> str:
    """Return a visible, direct command for a supported Python check preset."""
    root = Path(project).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Project root must be a directory")
    name = str(kind).strip().lower()
    if name == "test":
        from core.code_checks import detect_stack
        command = detect_stack(root).get("test_cmd")
        if not command:
            raise ValueError("No supported test command was detected")
        args = [str(value) for value in command]
    elif name in _MODULES:
        from core.code_checks import detect_stack
        stack = detect_stack(root)
        interpreter = stack.get("python")
        if not interpreter:
            raise ValueError(f"The {name} preset currently supports Python projects")
        args = [str(interpreter), "-m", *_MODULES[name]]
    else:
        raise ValueError("Unknown check preset")
    return subprocess.list2cmdline(args) if os.name == "nt" else shlex.join(args)
