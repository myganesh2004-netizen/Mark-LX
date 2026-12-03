"""Bounded, project-local snapshots and per-file restore for developer edits."""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import shutil
import stat
import uuid
from pathlib import Path


_IGNORE_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__",
                ".idea", ".pytest_cache", ".mypy_cache", ".ruff_cache",
                ".cache", ".tox", ".nox", ".next", "coverage", "cache",
                "memory", "logs", "uploads", "user_data", "userdata", "data",
                "dist", "build", "target", ".jarvis"}
_SECRET_NAMES = {".env", "api_keys.json", "secrets.enc", "secrets.key",
                 "credentials.json", "id_rsa", "id_ed25519"}
_SECRET_SUFFIXES = {".pem", ".p12", ".pfx", ".sqlite", ".sqlite3", ".db"}
_MAX_FILE_BYTES = 50 * 1024 * 1024
_MAX_TOTAL_BYTES = 250 * 1024 * 1024
_MAX_FILES = 20_000


def _root(path: str | Path) -> Path:
    root = Path(path).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("project root must be a folder")
    return root


def _skip_file(path: Path, root: Path) -> bool:
    relative = path.relative_to(root)
    parts = [part.lower() for part in relative.parts]
    name = parts[-1]
    return (name in _SECRET_NAMES or name.startswith(".env.") or
            Path(name).suffix.lower() in _SECRET_SUFFIXES or
            any(part in {".ssh", ".secrets", "secrets", "credentials"}
                for part in parts[:-1]))


def _files(root: Path):
    count = 0
    total = 0
    for current, dirs, names in os.walk(root, followlinks=False):
        base = Path(current)
        dirs[:] = sorted(d for d in dirs if d.lower() not in _IGNORE_DIRS
                         and not (base / d).is_symlink())
        for name in sorted(names):
            path = base / name
            if path.is_symlink() or _skip_file(path, root):
                continue
            try:
                info = path.stat()
                size = info.st_size
            except OSError:
                continue
            try:
                with path.open("rb") as handle:
                    if b"\0" in handle.read(8192):
                        continue
            except OSError:
                continue
            if size > _MAX_FILE_BYTES:
                raise ValueError(f"checkpoint blocked: {path.relative_to(root)} exceeds 50 MB")
            count += 1
            total += size
            if count > _MAX_FILES:
                raise ValueError("checkpoint blocked: project has more than 20,000 files")
            if total > _MAX_TOTAL_BYTES:
                raise ValueError("checkpoint blocked: snapshot would exceed 250 MB")
            yield path, size


def create_checkpoint(project: str | Path, label: str = "Agent change") -> dict:
    """Snapshot project files before edits; refuse to return a partial snapshot."""
    root = _root(project)
    checkpoint_id = uuid.uuid4().hex
    checkpoint_root = root / ".jarvis" / "checkpoints" / checkpoint_id
    staging = checkpoint_root.with_name(checkpoint_id + ".tmp")
    files_root = staging / "files"
    manifest = {"id": checkpoint_id, "label": str(label or "Agent change")[:80],
                "created": __import__("time").time(), "files": []}
    staging.parent.mkdir(parents=True, exist_ok=True)
    files_root.mkdir(parents=True, exist_ok=True)
    try:
        for source, size in _files(root):
            relative = source.relative_to(root)
            data = source.read_bytes()
            if b"\0" in data[:8192]:
                continue
            destination = files_root / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
            try:
                mode = stat.S_IMODE(source.stat().st_mode)
            except OSError:
                mode = None
            manifest["files"].append({
                "path": relative.as_posix(), "size": size,
                "sha256": hashlib.sha256(data).hexdigest(), "mode": mode,
            })
        (staging / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        checkpoint_root.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staging, checkpoint_root)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return {"id": checkpoint_id, "label": manifest["label"],
            "created": manifest["created"], "files": len(manifest["files"])}


def list_checkpoints(project: str | Path) -> list[dict]:
    root = _root(project)
    parent = root / ".jarvis" / "checkpoints"
    result = []
    if not parent.is_dir():
        return result
    for folder in parent.iterdir():
        if not folder.is_dir() or not folder.name.isalnum():
            continue
        try:
            manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
            if manifest.get("id") != folder.name or not isinstance(manifest.get("files"), list):
                continue
            result.append({"id": folder.name, "label": str(manifest.get("label", "Checkpoint")),
                           "created": float(manifest.get("created", 0)),
                           "files": len(manifest["files"])})
        except Exception:
            continue
    return sorted(result, key=lambda item: item["created"], reverse=True)


def changed_files(project: str | Path, checkpoint_id: str) -> list[dict]:
    root = _root(project)
    checkpoint, manifest = _manifest(root, checkpoint_id)
    before = {item["path"]: item for item in manifest["files"]}
    reviewed = set(manifest.get("reviewed", []))
    after = {}
    for path, _ in _files(root):
        relative = path.relative_to(root).as_posix()
        raw = path.read_bytes()
        after[relative] = hashlib.sha256(raw).hexdigest()
    changes = []
    for relative in sorted(set(before) | set(after)):
        old = before.get(relative)
        new_hash = after.get(relative)
        if old is None:
            kind = "created"
        elif new_hash is None:
            kind = "deleted"
        elif old["sha256"] != new_hash:
            kind = "modified"
        else:
            continue
        changes.append({"path": relative, "kind": kind,
                        "reviewed": relative in reviewed})
    return changes


def mark_reviewed(project: str | Path, checkpoint_id: str,
                  relative_paths: list[str]) -> list[str]:
    root = _root(project)
    checkpoint, manifest = _manifest(root, checkpoint_id)
    available = {item["path"] for item in changed_files(root, checkpoint_id)}
    reviewed = set(manifest.get("reviewed", []))
    marked = []
    for raw in dict.fromkeys(relative_paths):
        path = Path(str(raw).replace("\\", "/"))
        key = path.as_posix()
        _safe_project_path(root, key)
        if key in available:
            reviewed.add(key)
            marked.append(key)
    manifest["reviewed"] = sorted(reviewed)
    temporary = checkpoint / f".manifest.{uuid.uuid4().hex}.tmp"
    try:
        temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                             encoding="utf-8")
        os.replace(temporary, checkpoint / "manifest.json")
    finally:
        if temporary.exists():
            temporary.unlink()
    return marked


def unified_diff(project: str | Path, checkpoint_id: str, relative_path: str) -> str:
    root = _root(project)
    checkpoint, manifest = _manifest(root, checkpoint_id)
    entry = _manifest_entry(manifest, relative_path)
    current = _safe_project_path(root, relative_path)
    before_path = _safe_checkpoint_path(checkpoint, relative_path)
    before = before_path.read_bytes().decode("utf-8", errors="replace").splitlines(True) if entry else []
    after = current.read_bytes().decode("utf-8", errors="replace").splitlines(True) if current.is_file() else []
    return "".join(difflib.unified_diff(before, after, fromfile=f"before/{relative_path}",
                                       tofile=f"after/{relative_path}"))


def restore_files(project: str | Path, checkpoint_id: str,
                  relative_paths: list[str]) -> list[str]:
    """Restore only caller-selected changed paths after the UI's confirmation."""
    root = _root(project)
    checkpoint, manifest = _manifest(root, checkpoint_id)
    entries = {item["path"]: item for item in manifest["files"]}
    restored = []
    for raw_relative in dict.fromkeys(relative_paths):
        relative = Path(str(raw_relative).replace("\\", "/"))
        key = relative.as_posix()
        target = _safe_project_path(root, key)
        entry = entries.get(key)
        if entry is None:
            if target.is_file() and target.exists() and not _skip_file(target, root):
                target.unlink()
                restored.append(key)
            continue
        source = _safe_checkpoint_path(checkpoint, key)
        if not source.is_file():
            raise ValueError(f"checkpoint copy is missing for {key}")
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.restore")
        try:
            shutil.copyfile(source, temporary)
            if entry.get("mode") is not None:
                os.chmod(temporary, int(entry["mode"]))
            os.replace(temporary, target)
        finally:
            if temporary.exists():
                temporary.unlink()
        restored.append(key)
    return restored


def _manifest(root: Path, checkpoint_id: str) -> tuple[Path, dict]:
    if not str(checkpoint_id).isalnum() or len(str(checkpoint_id)) != 32:
        raise ValueError("invalid checkpoint id")
    checkpoint = (root / ".jarvis" / "checkpoints" / str(checkpoint_id)).resolve(strict=True)
    expected = (root / ".jarvis" / "checkpoints").resolve(strict=True)
    if checkpoint.parent != expected or not checkpoint.is_dir():
        raise ValueError("checkpoint is outside this project")
    manifest = json.loads((checkpoint / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("id") != checkpoint_id or not isinstance(manifest.get("files"), list):
        raise ValueError("checkpoint manifest is invalid")
    return checkpoint, manifest


def _manifest_entry(manifest: dict, relative: str) -> dict | None:
    key = Path(str(relative).replace("\\", "/")).as_posix()
    return next((item for item in manifest["files"] if item.get("path") == key), None)


def _safe_project_path(root: Path, relative: str) -> Path:
    rel = Path(str(relative).replace("\\", "/"))
    if rel.is_absolute() or ".." in rel.parts:
        raise ValueError("checkpoint path escapes the project")
    target = (root / rel).resolve()
    if target != root and root not in target.parents:
        raise ValueError("checkpoint path escapes the project")
    return target


def _safe_checkpoint_path(checkpoint: Path, relative: str) -> Path:
    rel = Path(str(relative).replace("\\", "/"))
    if rel.is_absolute() or ".." in rel.parts:
        raise ValueError("checkpoint path escapes its snapshot")
    target = (checkpoint / "files" / rel).resolve(strict=False)
    files_root = (checkpoint / "files").resolve(strict=True)
    if target != files_root and files_root not in target.parents:
        raise ValueError("checkpoint path escapes its snapshot")
    return target
