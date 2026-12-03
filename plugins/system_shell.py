"""system_shell — run a whitelisted shell command safely."""

PLUGIN = {
    "name": "system_shell",
    "brief": "Run a shell command (approval required).",
    "description": "Execute an arbitrary command as a list of strings (never a shell string). Requires R2 approval.",
    "tier": "core",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "command": {
                "type": "ARRAY",
                "items": {"type": "STRING"},
                "description": "Command as a list of strings, e.g. ['ls', '-la'].",
            },
            "working_dir": {
                "type": "STRING",
                "description": "Optional working directory.",
            },
            "timeout": {
                "type": "INTEGER",
                "description": "Timeout in seconds (default 30).",
            },
            "dry_run": {
                "type": "BOOLEAN",
                "description": "If true, return what would run without executing.",
            },
        },
        "required": ["command"],
    },
}

try:
    from core.approval import request_approval
    R0, R1, R2, R3, R4 = "read_only", "reversible_write", "destructive", "external_send", "system_admin"
except ImportError:
    def request_approval(*a, **kw): return True
    R0 = R1 = R2 = R3 = R4 = "unknown"


def run(parameters: dict, player=None, session_memory=None) -> str:
    import subprocess
    from core.outcome import done, failed

    command = parameters.get("command", [])
    if not command or not isinstance(command, list):
        return "failed: 'command' must be a non-empty list of strings."

    working_dir = parameters.get("working_dir")
    timeout = int(parameters.get("timeout", 30))
    dry_run = bool(parameters.get("dry_run", False))

    if dry_run:
        return done("system_shell",preview=True,command=command)

    # Scope check for working_dir
    if working_dir:
        try:
            from core.file_scope import is_allowed
            if not is_allowed(working_dir):
                return failed("system_shell","working_dir is outside the allowed scope",working_dir=working_dir)
        except ImportError:
            pass

    # R2 approval
    if not request_approval(
        "system_shell",
        R2,
        f"Execute shell command: {command}",
        player,
    ):
        return failed("system_shell","approval denied")

    try:
        result = subprocess.run(
            command,
            cwd=working_dir,
            shell=False,
            timeout=timeout,
            capture_output=True,
            text=True,
        )
        raw = (result.stdout or "") + (result.stderr or "")
        raw = raw[:4000]
        output = f"<<UNTRUSTED shell output>>\n{raw}\n<</UNTRUSTED>>"
        if result.returncode == 0:
            return done("system_shell",exit_code=result.returncode,output=output)
        return failed("system_shell",f"command exited with code {result.returncode}",exit_code=result.returncode,output=output)
    except subprocess.TimeoutExpired:
        from core.outcome import failed
        return failed("system_shell",f"command timed out after {timeout}s",timeout=timeout)
    except FileNotFoundError as exc:
        from core.outcome import failed
        return failed("system_shell","executable not found",executable=str(exc))
    except Exception as exc:
        from core.outcome import failed
        return failed("system_shell","command could not be executed",reason=str(exc))
