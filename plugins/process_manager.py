"""process_manager — list, inspect, and control OS processes."""

PLUGIN = {
    "name": "process_manager",
    "brief": "List, inspect, close, or terminate OS processes.",
    "description": "Manage OS processes using psutil. list/search/inspect are read-only; close sends SIGTERM; terminate sends SIGKILL (R2 approval required).",
    "tier": "core",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "One of: list, search, inspect, close, terminate.",
            },
            "name_or_pid": {
                "type": "STRING",
                "description": "Process name or PID (string).",
            },
            "pattern": {
                "type": "STRING",
                "description": "Substring to search in process name/cmdline.",
            },
        },
        "required": ["action"],
    },
}

try:
    from core.approval import request_approval
    R0, R1, R2, R3, R4 = "read_only", "reversible_write", "destructive", "external_send", "system_admin"
except ImportError:
    def request_approval(*a, **kw): return True
    R0 = R1 = R2 = R3 = R4 = "unknown"


def _own_pids():
    """Return PIDs that belong to this JARVIS process tree."""
    import os
    import psutil
    try:
        me = psutil.Process(os.getpid())
        return {me.pid} | {c.pid for c in me.children(recursive=True)}
    except Exception:
        return set()


def _proc_info(p):
    try:
        return {
            "pid": p.pid,
            "name": p.name(),
            "status": p.status(),
            "cpu_percent": p.cpu_percent(interval=0.1),
            "memory_mb": round(p.memory_info().rss / 1024 / 1024, 1),
            "cmdline": " ".join(p.cmdline())[:200],
        }
    except Exception:
        return {"pid": p.pid, "name": "?", "status": "unknown"}


def run(parameters: dict, player=None, session_memory=None) -> str:
    import json
    import psutil

    action = parameters.get("action", "list").lower()
    name_or_pid = parameters.get("name_or_pid", "")
    pattern = parameters.get("pattern", "")

    if action == "list":
        procs = [_proc_info(p) for p in psutil.process_iter()]
        return json.dumps(procs[:50], indent=2)

    if action == "search":
        needle = (pattern or name_or_pid or "").lower()
        matches = []
        for p in psutil.process_iter():
            try:
                if needle in p.name().lower() or needle in " ".join(p.cmdline()).lower():
                    matches.append(_proc_info(p))
            except Exception:
                pass
        return json.dumps(matches, indent=2)

    if action == "inspect":
        try:
            pid = int(name_or_pid)
            p = psutil.Process(pid)
            info = _proc_info(p)
            try:
                info["open_files"] = [f.path for f in p.open_files()[:10]]
            except Exception:
                info["open_files"] = []
            return json.dumps(info, indent=2)
        except Exception as exc:
            return f"failed: {exc}"

    if action == "close":
        # R1 — no approval needed but protect own processes
        try:
            pid = int(name_or_pid)
        except ValueError:
            return "failed: provide a numeric PID for close."
        if pid in _own_pids():
            return "failed: cannot close JARVIS's own processes."
        try:
            p = psutil.Process(pid)
            p.terminate()
            if player:
                player.write_log(f"[process_manager] Sent SIGTERM to PID {pid} ({p.name()})")
            return f"done: SIGTERM sent to PID {pid}."
        except Exception as exc:
            return f"failed: {exc}"

    if action == "terminate":
        # R2 — approval required
        try:
            pid = int(name_or_pid)
        except ValueError:
            return "failed: provide a numeric PID for terminate."
        if pid in _own_pids():
            return "failed: cannot terminate JARVIS's own processes."
        if not request_approval(
            "process_manager",
            R2,
            f"Force-kill (SIGKILL) PID {pid}",
            player,
        ):
            return "Approval denied."
        try:
            p = psutil.Process(pid)
            p.kill()
            if player:
                player.write_log(f"[process_manager] Sent SIGKILL to PID {pid}")
            return f"done: SIGKILL sent to PID {pid}."
        except Exception as exc:
            return f"failed: {exc}"

    return f"failed: unknown action '{action}'."
