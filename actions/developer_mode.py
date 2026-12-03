"""Explicitly open or close JARVIS's separate Developer Dashboard."""


def developer_mode(parameters: dict, player=None, **_kwargs) -> str:
    p = parameters or {}
    mode = str(p.get("mode") or "open").strip().lower()
    if mode not in {"open", "close", "status"}:
        return "Choose open, close, or status for Developer Mode."

    if mode == "status":
        try:
            from core import modes
            return f"The active JARVIS mode is {modes.current_mode()}."
        except Exception:
            return "I could not read the active mode."

    try:
        from core import modes
        target = "developer" if mode == "open" else "assistant"
        if not modes.switch_mode(target):
            return f"The {target} mode is not available."
        if player is not None:
            show = getattr(player, "show_developer_dashboard", None)
            if show:
                show(mode)
        if mode == "open":
            return ("Developer Mode is active. I opened the separate Developer "
                    "Dashboard and left the JARVIS HUD open. Ask me to explain, "
                    "plan, build, review, debug, or improve a project. In this "
                    "mode, prioritize software-development tools and use the "
                    "selected project folder as context when the user has chosen one.")
        return "Developer Mode is closed. The Developer Dashboard is hidden and the JARVIS HUD remains open."
    except Exception as exc:
        return f"I could not change Developer Mode: {exc}"


TOOL = {
    "name": "developer_mode",
    "description": (
        "Open or close the separate development workspace dashboard. Call with "
        "mode='open' when the user says switch to developer mode, enter coding "
        "mode, or open the developer dashboard. Call with mode='close' when "
        "they ask to switch back to assistant mode or close developer mode. "
        "The Developer Dashboard is a separate window and must not replace or "
        "collapse the current JARVIS HUD. Use mode='status' when asked which "
        "mode is active."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "mode": {
                "type": "STRING",
                "description": "open | close | status (default: open)",
            },
        },
        "required": [],
    },
    "handler": developer_mode,
}
