"""Project tool policies are path-scoped, persistent, and fail closed."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from core.developer import policies


def test_policy_defaults_and_project_local_persistence(tmp_path):
    project = tmp_path / "policy-project"
    project.mkdir()
    defaults = policies.get_policy(project)
    assert defaults["dev_agent.improve"] == "allow"
    assert defaults["project.run"] == "ask"
    assert defaults["dependency.install"] == "deny"
    policies.set_rule(project, "dev_agent.improve", "ask")
    policies.set_rule(project, "custom.tool", "deny")
    restored = policies.get_policy(project)
    assert restored["dev_agent.improve"] == "ask"
    assert restored["custom.tool"] == "deny"
    assert (project / ".jarvis" / "tool_policy.json").is_file()


def test_policy_rejects_invalid_names_modes_and_escape(tmp_path):
    project = tmp_path / "policy-project"
    project.mkdir()
    with pytest.raises(ValueError, match="invalid tool name"):
        policies.set_rule(project, "../tool", "allow")
    with pytest.raises(ValueError, match="must be allow"):
        policies.set_rule(project, "tool.name", "maybe")
    outside = tmp_path / "outside"
    outside.mkdir()
    (project / ".jarvis").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="escapes"):
        policies.set_rule(project, "tool.name", "deny")


def test_authorize_obeys_allow_ask_deny_and_fails_closed(tmp_path, monkeypatch):
    project = tmp_path / "policy-project"
    project.mkdir()
    calls = []
    monkeypatch.setattr("core.approval.request_approval",
                        lambda *args, **kwargs: calls.append((args, kwargs)) or True)
    assert policies.authorize(project, "dev_agent.improve", "reversible_write", "build")
    assert not calls
    assert policies.authorize(project, "project.run", "system_admin", "run")
    assert len(calls) == 1
    policies.set_rule(project, "project.run", "deny")
    assert not policies.authorize(project, "project.run", "system_admin", "run")
    monkeypatch.setattr("core.approval.request_approval", lambda *args, **kwargs: False)
    policies.set_rule(project, "project.run", "ask")
    assert not policies.authorize(project, "project.run", "system_admin", "run")


def test_code_helper_run_obeys_ask_policy_before_execution(tmp_path, monkeypatch):
    from core import developer_workspace, modes
    from core.developer.plans import save_plan
    from actions import code_helper

    project = tmp_path / "approved-project"
    project.mkdir()
    (project / "app.py").write_text("print('safe')\n", encoding="utf-8")
    previous_mode = modes.current_mode()
    developer_workspace.select(str(project))
    assert developer_workspace.trust(str(project))
    plan = save_plan(project, "# Plan\n## Requirements\nRun app.\n"
                     "## Implementation Plan\n1. Run app.py. Estimate 1 minute. "
                     "Files: app.py. Acceptance: output is safe.\n", "approved")
    assert developer_workspace.set_work_mode("build", plan["id"])
    policies.set_rule(project, "code_helper.run", "ask")
    executed = []
    monkeypatch.setattr(code_helper, "_developer_guard", lambda *args: None)
    monkeypatch.setattr(code_helper, "_checkpoint_before_developer_change",
                        lambda *args, **kwargs: None)
    monkeypatch.setattr(code_helper, "_run_action", lambda *args: executed.append(True) or "ran")

    class Player:
        def __init__(self, approved):
            self.approved = approved

        def request_approval(self, *_args):
            return self.approved

    try:
        modes.switch_mode("developer")
        denied = code_helper.code_helper({"action": "run", "file_path": "app.py"},
                                         player=Player(False))
        assert "declined" in denied
        assert not executed
        approved = code_helper.code_helper({"action": "run", "file_path": "app.py"},
                                           player=Player(True))
        assert approved == "ran"
        assert executed == [True]
    finally:
        modes.switch_mode(previous_mode)
        developer_workspace.untrust()


def test_denied_project_test_policy_skips_runtime_execution(tmp_path, monkeypatch):
    from actions import dev_agent
    from core import code_checks

    called = []
    monkeypatch.setattr(code_checks, "static_problems", lambda *_: {})
    monkeypatch.setattr(code_checks, "runtime_problems",
                        lambda *_args, **_kwargs: pytest.fail("runtime import must be skipped"))
    monkeypatch.setattr(code_checks, "run_tests",
                        lambda *_args, **_kwargs: pytest.fail("tests must be skipped"))
    dev_agent._job_cancel.clear()
    result = dev_agent._test_and_fix(
        tmp_path, {"app.py": "print('no execution')\n"}, [], {}, "", "", None,
        stack={"test_cmd": "pytest", "test_name": "pytest", "profiles": []},
        allow_runtime_tests=False,
    )
    assert result == {}
    assert not called


def test_jarvis_ui_approval_bridge_marshals_to_qt_thread():
    import threading
    from PyQt6.QtCore import QObject, pyqtSignal, pyqtSlot, QEventLoop, QTimer
    from PyQt6.QtWidgets import QApplication
    from ui import JarvisUI

    app = QApplication.instance() or QApplication([])

    class Bridge(QObject):
        approval = pyqtSignal(str, str, str, object, object)

        def __init__(self):
            super().__init__()
            self.approval.connect(self.resolve)
            self.request = None

        @pyqtSlot(str, str, str, object, object)
        def resolve(self, tool, risk, description, completed, result):
            self.request = (tool, risk, description)
            result["approved"] = True
            completed.set()

    ui = object.__new__(JarvisUI)
    bridge = Bridge()
    ui._win = bridge
    ui._win._approval_request_sig = bridge.approval
    result = []
    worker = threading.Thread(
        target=lambda: result.append(ui.request_approval("project.test", "system_admin", "run tests")),
        daemon=True,
    )
    assert not ui.request_approval("main-thread-call", "system_admin", "must not block")
    worker.start()
    loop = QEventLoop()
    timer = QTimer()
    timer.setInterval(10)
    timer.timeout.connect(lambda: loop.quit() if not worker.is_alive() else None)
    timer.start()
    loop.exec()
    timer.stop()
    worker.join(timeout=1)
    assert result == [True]
    assert bridge.request == ("project.test", "system_admin", "run tests")
