from plugins import jarvis_desktop


def test_plugin_metadata():
    assert jarvis_desktop.PLUGIN["name"] == "jarvis_desktop"
    assert "audit" in jarvis_desktop.PLUGIN["parameters"]["properties"]["action"]["enum"]
    assert "second_brain_setup" in jarvis_desktop.PLUGIN["parameters"]["properties"]["action"]["enum"]
    assert "task_agents" in jarvis_desktop.PLUGIN["parameters"]["properties"]["action"]["enum"]
    assert "routine_add" in jarvis_desktop.PLUGIN["parameters"]["properties"]["action"]["enum"]
    assert "mode_switch" in jarvis_desktop.PLUGIN["parameters"]["properties"]["action"]["enum"]
    assert "live_status" in jarvis_desktop.PLUGIN["parameters"]["properties"]["action"]["enum"]


def test_audit_is_structured_and_never_raises():
    result = jarvis_desktop.run({"action": "audit"})
    assert result.startswith("status=done ")
    assert "audit=" in result


def test_unknown_action_fails_cleanly():
    result = jarvis_desktop.run({"action": "not-a-real-action"})
    assert result.startswith("status=failed ")
    assert "unknown action" in result


def test_live_status_reports_model_configuration():
    result = jarvis_desktop.run({"action": "live_status"})
    assert result.startswith("status=done ")
    assert "live_model=" in result


def test_modes_list_uses_native_mode_registry():
    result = jarvis_desktop.run({"action": "modes_list"})
    assert result.startswith("status=done ")
    assert "modes=" in result


def test_task_agents_uses_native_agent_profiles():
    result = jarvis_desktop.run({"action": "task_agents"})
    assert result.startswith("status=done ")
    assert "agents=" in result
