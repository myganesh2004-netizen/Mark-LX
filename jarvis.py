"""Launch the unified JARVIS desktop application from the project root."""
from __future__ import annotations

import os
from pathlib import Path
import runpy
import sys


ROOT = Path(__file__).resolve().parent
ENTRY_POINT = ROOT / "main.py"


def main() -> None:
    if not ENTRY_POINT.is_file():
        raise SystemExit(f"JARVIS application files are missing: {ENTRY_POINT}")
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    runpy.run_path(str(ENTRY_POINT), run_name="__main__")


if __name__ == "__main__":
    main()
