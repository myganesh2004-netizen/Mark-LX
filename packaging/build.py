"""Build the canonical Python desktop app with the current platform's Python."""
from __future__ import annotations

import argparse
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import zipfile
import os

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--clean", action="store_true", help="remove previous package output first")
    parser.add_argument("--onefile", action="store_true", help="build one Windows executable in the project root")
    args = parser.parse_args()
    dist, work = ROOT / "dist", ROOT / "build" / "pyinstaller"
    browser_root = ROOT / "build" / "playwright-browsers"
    if args.onefile and sys.platform != "win32":
        parser.error("--onefile currently produces a Windows executable; use the regular build on macOS/Linux")
    onefile_dir = ROOT
    build_work = ROOT / "build" / ("pyinstaller-onefile" if args.onefile else "pyinstaller")
    if args.clean:
        outputs = (onefile_dir / "Jarvise.exe", dist) if args.onefile else (dist / "Jarvis", dist / "Jarvis.app")
        for path in (*outputs, build_work, browser_root):
            if path.is_dir():
                shutil.rmtree(path)
            elif path.exists():
                path.unlink()
        if not args.onefile:
            for archive in dist.glob("Jarvis-*"):
                if archive.is_file():
                    archive.unlink()
    if not args.onefile:
        dist.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["PLAYWRIGHT_BROWSERS_PATH"] = str(browser_root)
    browser_setup = subprocess.run(
        [sys.executable, "-m", "playwright", "install", "chromium"],
        cwd=ROOT, env=env, check=False,
    )
    if browser_setup.returncode:
        print("Playwright browsers are required for the full JARVIS feature set; package build stopped.")
        return browser_setup.returncode
    destination = onefile_dir if args.onefile else dist
    spec = ROOT / "packaging" / ("Jarvise.spec" if args.onefile else "Jarvis.spec")
    command = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
        "--distpath", str(destination), "--workpath", str(build_work),
        str(spec),
    ]
    result = subprocess.run(command, cwd=ROOT, env=env, check=False)
    if result.returncode:
        return result.returncode

    arch = platform.machine().lower()
    if arch in {"amd64", "x86_64"}:
        arch = "x64"
    elif arch in {"arm64", "aarch64"}:
        arch = "arm64"
    if args.onefile:
        print(f"Created {onefile_dir / 'Jarvise.exe'}")
        return 0
    elif sys.platform == "win32":
        source, archive = dist / "Jarvis", dist / f"Jarvis-windows-{arch}.zip"
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for file in source.rglob("*"):
                if file.is_file():
                    zf.write(file, Path("Jarvis") / file.relative_to(source))
    elif sys.platform == "darwin":
        source, archive = dist / "Jarvis.app", dist / f"Jarvis-macos-{arch}.zip"
        return subprocess.run(["ditto", "-c", "-k", "--keepParent", str(source), str(archive)], check=False).returncode
    else:
        source, archive = dist / "Jarvis", dist / f"Jarvis-linux-{arch}.tar.gz"
        with tarfile.open(archive, "w:gz") as tf:
            tf.add(source, arcname="Jarvis")
    print(f"Created {archive}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
