"""Shared path resolution for the source tree and frozen desktop build."""
from pathlib import Path
import sys


def get_base_dir(source_file: str, *, levels: int = 2) -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    path = Path(source_file).resolve()
    for _ in range(max(1, levels)):
        path = path.parent
    return path
