"""JARVIS smartphone companion plugin package."""

from __future__ import annotations

# Tests and integrations may hold the package-level connection reference. Keep
# it synchronized with the implementation module so approval dispatch and
# shutdown paths use the same live connection.
_connection = None

from plugins.smartphone_access import plugin as _plugin


PLUGIN = _plugin.PLUGIN
PLUGIN_SETTINGS = _plugin.PLUGIN_SETTINGS


def dispatch_mobile_approval(tool_name: str, risk_class: str, description: str) -> bool:
    _plugin._connection = _connection
    return _plugin.dispatch_mobile_approval(tool_name, risk_class, description)


def handle_approval_response(payload: dict) -> bool:
    return _plugin.handle_approval_response(payload)


def run(parameters: dict, player=None, session_memory=None) -> str:
    global _connection
    _plugin._connection = _connection
    result = _plugin.run(parameters, player=player, session_memory=session_memory)
    _connection = _plugin._connection
    return result


def initialize() -> None:
    return _plugin.initialize()


def shutdown() -> None:
    global _connection
    _plugin.shutdown()
    _connection = _plugin._connection
