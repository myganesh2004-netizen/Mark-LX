"""Single-file Windows build of the canonical Python desktop app."""
from pathlib import Path
import sys
from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve().parent
APP = ROOT
sys.path.insert(0, str(ROOT))

datas = []
for folder in ("actions", "plugins", "providers", "services", "dashboard", "gui", "core", "memory"):
    src = APP / folder
    if src.is_dir():
        for file in src.rglob("*.py"):
            rel = file.relative_to(APP)
            if "tests" in rel.parts or file.name.startswith("test_") or file.name == "_tests.py":
                continue
            datas.append((str(file), str(rel.parent)))
for folder in ("agents", "modes", "dashboard/static", "plugins/smartphone_access/android"):
    src = APP / folder
    if src.is_dir():
        for file in src.rglob("*"):
            if file.is_file():
                datas.append((str(file), str(file.relative_to(APP).parent)))
browser_root = ROOT / "build" / "playwright-browsers"
if browser_root.is_dir():
    for file in browser_root.rglob("*"):
        if file.is_file():
            datas.append((str(file), str(Path("ms-playwright") / file.relative_to(browser_root).parent)))
for rel in ("core/prompt.txt", "core/face_model.obj", "config/models.json", "config/jarvis.ico"):
    file = APP / rel
    if file.is_file():
        datas.append((str(file), str(Path(rel).parent)))
world_data = APP / "gui" / "world_countries.json"
if world_data.is_file():
    datas.append((str(world_data), "gui"))

hiddenimports = []
for package in ("actions", "plugins", "providers", "services", "dashboard", "gui", "core", "memory"):
    hiddenimports += collect_submodules(package)
hiddenimports = [
    name for name in hiddenimports
    if not name.endswith("._tests") and ".tests." not in name and not name.endswith(".test")
]

a = Analysis(
    [str(ROOT / "main.py")], pathex=[str(ROOT)], binaries=[], datas=datas,
    hiddenimports=hiddenimports, hookspath=[], hooksconfig={},
    runtime_hooks=[str(ROOT / "packaging" / "runtime_hook.py")],
    excludes=["pytest", "_pytest"], noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [], name="Jarvise", debug=False,
    bootloader_ignore_signals=False, strip=False, upx=False, console=False,
    icon=str(APP / "config" / "jarvis.ico"),
)
