"""Keep windowed-build diagnostics in the per-user data directory."""
from pathlib import Path
import os
import platform
import sys


if platform.system() == "Windows":
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
elif platform.system() == "Darwin":
    base = Path.home() / "Library" / "Application Support"
else:
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
log_dir = base / "Jarvis" / "logs"
log_dir.mkdir(parents=True, exist_ok=True)
log = (log_dir / "console.log").open("a", encoding="utf-8", buffering=1)
sys.stdout = log
sys.stderr = log
if getattr(sys, "frozen", False):
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(Path(sys._MEIPASS) / "ms-playwright"))
