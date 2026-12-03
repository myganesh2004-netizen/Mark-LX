"""Coverage for the Developer Dashboard's direct project process runner."""
from __future__ import annotations

import os
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEventLoop, QTimer
from PyQt6.QtGui import QImage, QPainter, QTextCursor
from PyQt6.QtWidgets import QApplication, QMessageBox, QInputDialog, QFileDialog

from core import developer_workspace
from core.developer import events as developer_events
from core.developer.checkpoints import create_checkpoint
from core.developer.plans import save_plan
from gui.developer_dashboard import DeveloperDashboard
from services.project_processes import ProjectProcess

_APP = QApplication.instance() or QApplication([])


def _command(args: list[str]) -> str:
    return subprocess.list2cmdline(args) if os.name == "nt" else shlex.join(args)


def _stop_dashboard_animations(dashboard):
    dashboard._reactor_core.stop_animation()
    dashboard._assistant_reactor.stop_animation()


def test_dashboard_core_uses_shared_reactor_renderer_and_paints():
    from gui.developer_dashboard import _ReactorCore
    from gui.reactor import Reactor3D

    core = _ReactorCore()
    try:
        assert isinstance(core._renderer, Reactor3D)
        core.resize(360, 280)
        core.set_active(True)
        core._last_frame = time.monotonic() - 0.05
        core._tick()
        assert core._renderer.spin > 0

        image = QImage(core.size(), QImage.Format.Format_ARGB32)
        image.fill(0)
        painter = QPainter(image)
        core.render(painter)
        painter.end()
        assert not image.isNull()
        assert core._renderer._cache_key is not None
    finally:
        core.stop_animation()
        core.deleteLater()


def test_code_editor_builds_local_intellisense_suggestions():
    from gui.developer_dashboard import CodeEditor

    editor = CodeEditor()
    editor.setPlainText("def workspace_symbol():\n    return len([])\n")
    editor._refresh_completion_words()
    suggestions = editor._completion_model.stringList()
    assert "workspace_symbol" in suggestions
    assert "return" in suggestions
    assert "len" in suggestions
    editor.deleteLater()


def test_split_editor_shares_document_and_dirty_state():
    from gui.developer_dashboard import CodeEditor

    dashboard = DeveloperDashboard()
    primary = CodeEditor()
    primary.setPlainText("before")
    state = {"editor": primary, "path": Path("example.py"), "newline": "\n",
             "bom": False, "dirty": False, "highlighter": None}
    dashboard._editor_sessions[primary] = state
    dashboard._editor_tabs.removeTab(0)
    dashboard._editor_tabs.addTab(primary, "example.py")
    dashboard._editor_tabs.setTabsClosable(True)
    dashboard._activate_editor(primary)

    dashboard._open_editor_to_side()
    replica = dashboard._split_editor_tabs.currentWidget()
    assert replica is not primary
    assert replica.document() is primary.document()
    replica.setPlainText("after")
    assert primary.toPlainText() == "after"
    assert state["dirty"] is True
    assert dashboard._any_editor_dirty()

    dashboard._remove_split_view(0)
    assert dashboard._editor_sessions.get(primary) is state
    _stop_dashboard_animations(dashboard)
    for session in dashboard._terminal_sessions.values():
        session["runner"].deleteLater()
    dashboard._reactor_core.stop_animation()
    dashboard.deleteLater()
    primary.deleteLater()
    _APP.processEvents()


def test_workbench_activity_rail_switches_views_and_ai_sidebar():
    dashboard = DeveloperDashboard()
    dashboard.set_mode("open")
    assert dashboard.isVisible()
    assert dashboard._mode.text() == "● DEVELOPER MODE"
    dashboard.set_mode("close")
    assert set(dashboard._activity_buttons) == {
        "CODE EDITOR", "SEARCH", "SOURCE CONTROL", "AI ASSISTANT"}
    dashboard._navigate_workspace("SEARCH")
    assert dashboard._workspace_tabs.tabText(dashboard._workspace_tabs.currentIndex()) == "SEARCH"
    assert dashboard._activity_buttons["SEARCH"].isChecked()

    dashboard._navigate_workspace("AI ASSISTANT")
    assert dashboard._assistant_panel.isHidden()
    assert dashboard._activity_buttons["AI ASSISTANT"].isChecked()
    dashboard._navigate_workspace("AI ASSISTANT")
    assert not dashboard._assistant_panel.isHidden()
    assert dashboard._center_stack.count() == 2
    assert dashboard._terminal_panel.parent() is dashboard._center_stack
    dashboard.set_listening_state(True)
    assert dashboard._assistant_reactor._listening is True
    assert dashboard._assistant_voice_status.text() == "MICROPHONE LISTENING"
    assert dashboard._find_input.isHidden()
    dashboard._focus_find()
    assert not dashboard._find_input.isHidden()
    assert dashboard._replace_input.isHidden()
    dashboard._close_find_bar()
    assert dashboard._find_input.isHidden()

    _stop_dashboard_animations(dashboard)
    for session in dashboard._terminal_sessions.values():
        session["runner"].deleteLater()
    dashboard._reactor_core.stop_animation()
    dashboard._assistant_reactor.stop_animation()
    dashboard.deleteLater()
    _APP.processEvents()


def test_main_window_can_open_the_developer_dashboard():
    from gui.window import MainWindow

    main_window = MainWindow("face.png")
    try:
        main_window._set_developer_dashboard_mode("open")
        _APP.processEvents()
        dashboard = main_window._developer_dashboard
        assert dashboard is not None and dashboard.isVisible()
        assert dashboard._mode.text() == "● DEVELOPER MODE"
        assert dashboard._assistant_reactor._listening is True
    finally:
        if main_window._developer_dashboard is not None:
            dashboard = main_window._developer_dashboard
            dashboard.set_mode("close")
            _stop_dashboard_animations(dashboard)
            dashboard.deleteLater()
        main_window.hide()
        main_window.deleteLater()
        _APP.processEvents()


def test_terminal_sessions_capture_output_separately(tmp_path):
    dashboard = DeveloperDashboard()
    second_id = dashboard._register_terminal_session("Terminal 2")
    first_id = next(key for key in dashboard._terminal_sessions if key != second_id)
    first = dashboard._terminal_sessions[first_id]
    second = dashboard._terminal_sessions[second_id]
    assert first["runner"] is not second["runner"]

    loop = QEventLoop()
    finished = set()
    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    for session_id, session, marker in (
            (first_id, first, "first-terminal-marker"),
            (second_id, second, "second-terminal-marker")):
        session["runner"].completed.connect(
            lambda _code, _state, key=session_id:
            (finished.add(key), loop.quit() if len(finished) == 2 else None))
        assert session["runner"].start(
            _command([sys.executable, "-c", f"print('{marker}')"]), str(tmp_path))
    timer.start(8000)
    loop.exec()
    timer.stop()
    _APP.processEvents()

    assert finished == {first_id, second_id}
    assert "first-terminal-marker" in first["output"].toPlainText()
    assert "second-terminal-marker" in second["output"].toPlainText()
    assert "second-terminal-marker" not in first["output"].toPlainText()
    assert "first-terminal-marker" not in second["output"].toPlainText()
    _stop_dashboard_animations(dashboard)
    for session in dashboard._terminal_sessions.values():
        session["runner"].deleteLater()
    dashboard._reactor_core.stop_animation()
    dashboard.deleteLater()
    _APP.processEvents()


def test_project_process_accepts_stdin_lines(tmp_path):
    runner = ProjectProcess()
    output = []
    result = []
    loop = QEventLoop()
    runner.output.connect(lambda _stream, text: output.append(text))
    runner.completed.connect(lambda code, state: (result.append((code, state)), loop.quit()))
    runner.status.connect(
        lambda status: runner.write_input("dashboard-input\n") if status == "RUNNING" else None)
    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    snippet = "import sys; print('ready', flush=True); print('received:' + sys.stdin.readline().strip(), flush=True)"
    assert runner.start(_command([sys.executable, "-c", snippet]), str(tmp_path))
    timer.start(8000)
    loop.exec()
    timer.stop()
    _APP.processEvents()
    assert result == [(0, "normal")]
    assert "received:dashboard-input" in "".join(output)
    runner.deleteLater()


def _run(command: str, project: Path, timeout_ms: int = 8000):
    runner = ProjectProcess()
    output = []
    errors = []
    result = []
    loop = QEventLoop()
    runner.output.connect(lambda stream, text: output.append((stream, text)))
    runner.error.connect(errors.append)
    runner.completed.connect(lambda code, state: (result.append((code, state)), loop.quit()))
    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    assert runner.start(command, str(project))
    timer.start(timeout_ms)
    loop.exec()
    timer.stop()
    _APP.processEvents()
    return runner, output, errors, result


def test_project_process_streams_both_channels_and_exit_code(tmp_path):
    snippet = "import sys; print('out-marker'); print('err-marker', file=sys.stderr); sys.exit(3)"
    runner, output, errors, result = _run(_command([sys.executable, "-c", snippet]), tmp_path)
    assert result == [(3, "normal")]
    assert any(stream == "stdout" and "out-marker" in text for stream, text in output)
    assert any(stream == "stderr" and "err-marker" in text for stream, text in output)
    assert not errors
    assert not runner.is_running


def test_project_process_rejects_missing_project(tmp_path):
    runner = ProjectProcess()
    errors = []
    runner.error.connect(errors.append)
    assert not runner.start("python main.py", str(tmp_path / "missing"))
    _APP.processEvents()
    assert errors and "Project folder is unavailable" in errors[-1]


def test_developer_events_are_typed_and_session_scoped():
    from core import events as app_events
    session_id = developer_events.new_session_id()
    received = []
    app_events.subscribe("developer.event", received.append)
    event = developer_events.emit("process.exited", session_id, "sample",
                                  exit_code=0, state="normal")
    assert event.type == "process.exited"
    assert event.session_id == session_id
    assert event.project == "sample"
    assert event.to_dict()["data"] == {"exit_code": 0, "state": "normal"}
    assert received[-1]["data"] == event.to_dict()


def test_session_feed_persists_bounded_metadata_without_raw_messages(tmp_path):
    session_id = developer_events.new_session_id()
    developer_events.emit("process.error", session_id, str(tmp_path),
                          message="private output token=secret-value", code=1)
    rows = developer_events.read_session_events(tmp_path, session_id)
    assert len(rows) == 1
    assert rows[0]["data"] == {"code": 1, "message_length": 33}
    assert "private output" not in str(rows[0])
    assert developer_events.list_sessions(tmp_path)[0]["session_id"] == session_id


def test_dashboard_runs_only_after_trust_and_per_run_approval(tmp_path, monkeypatch):
    project = tmp_path / "sample"
    project.mkdir()
    (project / "main.py").write_text("print('dashboard-run-marker')\n", encoding="utf-8")
    audit = __import__("core.audit", fromlist=["record"])
    monkeypatch.setattr(audit, "record", lambda *args, **kwargs: "audit-test")
    prompts = []

    def approve(*args, **kwargs):
        prompts.append(str(args[1]) if len(args) > 1 else "")
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "warning", staticmethod(approve))
    developer_workspace.untrust()
    dashboard = DeveloperDashboard()
    dashboard.set_project(str(project))
    dashboard._request_project_run()
    assert not dashboard._process_runner.is_running
    assert any("Trust required" in prompt for prompt in prompts)

    assert developer_workspace.trust(str(project))
    dashboard._update_run_controls()
    assert not dashboard._run_button.isEnabled()
    dashboard._plan_content.setPlainText(
        "# Plan\n## Requirements\nA sample Python app.\n\n"
        "## Implementation Plan\n1. Run the app. Estimate: 1 minute. "
        "Files: main.py. Acceptance: it prints the expected marker.\n")
    dashboard._approve_and_build()
    assert dashboard._run_button.isEnabled()
    loop = QEventLoop()
    dashboard._process_runner.completed.connect(lambda *_: loop.quit())
    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    dashboard._request_project_run()
    timer.start(8000)
    loop.exec()
    timer.stop()
    assert "dashboard-run-marker" in dashboard._terminal.toPlainText()
    first_events = developer_events.read_session_events(
        project, dashboard._developer_session_id)
    exits = [event for event in first_events if event["type"] == "process.exited"]
    assert exits and exits[-1]["data"]["duration_seconds"] >= 0
    assert dashboard._process_run_count == 1
    assert dashboard._process_success_count == 1
    assert any("Approve project command?" in prompt for prompt in prompts)
    assert not dashboard._process_runner.is_running
    assert dashboard._restart_button.isEnabled()
    dashboard._restart_button.click()
    timer.start(8000)
    loop.exec()
    timer.stop()
    assert dashboard._terminal.toPlainText().count("dashboard-run-marker") >= 2
    assert len([prompt for prompt in prompts if "Approve project command?" in prompt]) == 2

    _stop_dashboard_animations(dashboard)
    dashboard._globe.stop_animation()
    dashboard.deleteLater()
    developer_workspace.untrust()
    _APP.processEvents()


def test_project_policy_denies_install_commands_before_run_approval(tmp_path, monkeypatch):
    from gui.developer_dashboard import _project_command_effects
    project = tmp_path / "policy-run"
    project.mkdir()
    (project / "main.py").write_text("print('ok')\n", encoding="utf-8")
    effects = _project_command_effects("python -m pip install package-name")
    assert "dependency.install" in effects
    assert "network.command" in effects
    prompts = []
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(
        lambda *args, **kwargs: prompts.append(args) or QMessageBox.StandardButton.Yes))
    developer_workspace.untrust()
    dashboard = DeveloperDashboard()
    dashboard.set_project(str(project))
    assert developer_workspace.trust(str(project))
    plan = save_plan(project,
                     "# Plan\n## Requirements\nRun a project command.\n"
                     "## Implementation Plan\n1. Run main.py. Estimate 1 minute. "
                     "Files: main.py. Acceptance: app prints ok.\n", "approved")
    assert developer_workspace.set_work_mode("build", plan["id"])
    dashboard._run_command.setText("python -m pip install package-name")
    dashboard._request_project_run()
    assert not prompts
    assert "dependency.install" in dashboard._terminal.toPlainText()
    assert not dashboard._process_runner.is_running
    _stop_dashboard_animations(dashboard)
    dashboard._globe.stop_animation()
    dashboard.deleteLater()
    developer_workspace.untrust()
    _APP.processEvents()


def test_custom_slash_command_shows_effects_before_sending_to_agent(tmp_path, monkeypatch):
    project = tmp_path / "custom-command"
    commands = project / ".jarvis" / "commands"
    commands.mkdir(parents=True)
    (commands / "review-security.md").write_text(
        "---\ntitle: Review selected code\neffects: read project files and summarize\n---\n"
        "Review {{input}} and list the highest-impact improvements.", encoding="utf-8")
    prompts = []
    sent = []
    monkeypatch.setattr(QMessageBox, "question", staticmethod(
        lambda *args, **kwargs: prompts.append(args[2]) or QMessageBox.StandardButton.Yes))
    dashboard = DeveloperDashboard(command_callback=lambda request: sent.append(request))
    dashboard._ask = sent.append
    dashboard.set_project(str(project))
    assert dashboard._run_slash_command("/review-security main.py")
    assert sent == ["Review main.py and list the highest-impact improvements."]
    assert "read project files and summarize" in prompts[0]
    assert "normal approvals" in prompts[0]
    assert not dashboard._run_slash_command("/missing-command")
    _stop_dashboard_animations(dashboard)
    dashboard._globe.stop_animation()
    dashboard.deleteLater()
    _APP.processEvents()


def test_refactor_and_test_generation_slash_commands_route_through_review_workflow(tmp_path):
    project = tmp_path / "inline-requests"
    project.mkdir()
    target = project / "module.py"
    target.write_text("def total(items): return sum(items)\n", encoding="utf-8")
    dashboard = DeveloperDashboard()
    dashboard.set_project(str(project))
    dashboard._selected_file = str(target)
    requests = []
    dashboard._ask = requests.append
    assert dashboard._run_slash_command("/refactor")
    assert dashboard._run_slash_command("/add-tests")
    assert "approved Developer Mode plan" in requests[0]
    assert "checkpoint review" in requests[0]
    assert "do not execute tests automatically" in requests[1]
    _stop_dashboard_animations(dashboard)
    dashboard._globe.stop_animation()
    dashboard.deleteLater()
    _APP.processEvents()


def test_test_slash_command_only_selects_a_reviewable_check(tmp_path):
    project = tmp_path / "test-selection"
    (project / "tests").mkdir(parents=True)
    (project / "tests" / "test_app.py").write_text(
        "def test_app(): assert True\n", encoding="utf-8")
    dashboard = DeveloperDashboard()
    dashboard.set_project(str(project))
    assert dashboard._run_slash_command("/test")
    assert "pytest" in dashboard._run_command.text() or "unittest" in dashboard._run_command.text()
    assert not dashboard._process_runner.is_running
    _stop_dashboard_animations(dashboard)
    dashboard._globe.stop_animation()
    dashboard.deleteLater()
    _APP.processEvents()


def test_approved_plan_tasks_dispatch_sequentially_and_stay_in_review(tmp_path, monkeypatch):
    from core.developer.tasks import load_tasks
    project = tmp_path / "sequential-plan"
    project.mkdir()
    audit = __import__("core.audit", fromlist=["record"])
    monkeypatch.setattr(audit, "record", lambda *args, **kwargs: "audit-test")
    sent = []
    sent_event = threading.Event()

    def capture(request):
        sent.append(request)
        sent_event.set()

    developer_workspace.untrust()
    dashboard = DeveloperDashboard(command_callback=capture)
    dashboard.set_project(str(project))
    assert developer_workspace.trust(str(project))
    dashboard._plan_content.setPlainText(
        "# Plan\n## Requirements\nTwo small changes.\n\n"
        "## Implementation Plan\n"
        "1. Add the first module. Files: first.py. Acceptance: first module exists.\n"
        "2. Add the second module. Files: second.py. Acceptance: second module exists.\n")
    dashboard._approve_and_build()
    assert sent_event.wait(2)
    assert "Add the first module" in sent[0]
    assert "Add the second module" not in sent[0]
    assert dashboard._sequential_build is not None
    first_task = dashboard._sequential_build["tasks"][0]
    first_started = time.time() + 0.01
    dashboard.sync_agent_task_activity({
        "path": str(project), "started": first_started, "finished": None,
        "status": "writing", "files": {"first.py": {"state": "writing"}},
    })
    sent_event.clear()
    dashboard.sync_agent_task_activity({
        "path": str(project), "started": first_started,
        "finished": first_started + 1, "status": "done",
        "files": {"first.py": {"state": "done"}},
    })
    _APP.processEvents()
    assert sent_event.wait(2)
    assert len(sent) == 2
    assert "Add the second module" in sent[1]
    tasks = load_tasks(project, dashboard._current_plan_id,
                       dashboard._plan_content.toPlainText())
    assert tasks[0]["status"] == "review"
    assert tasks[1]["status"] == "in_progress"

    second_task = dashboard._sequential_build["tasks"][1]
    second_started = max(time.time() + 0.01,
                         dashboard._sequential_build["awaiting_since"] + 0.01)
    dashboard.sync_agent_task_activity({
        "path": str(project), "started": second_started, "finished": None,
        "status": "writing", "files": {"second.py": {"state": "writing"}},
    })
    dashboard.sync_agent_task_activity({
        "path": str(project), "started": second_started,
        "finished": second_started + 1, "status": "done",
        "files": {"second.py": {"state": "done"}},
    })
    _APP.processEvents()
    tasks = load_tasks(project, dashboard._current_plan_id,
                       dashboard._plan_content.toPlainText())
    assert [task["status"] for task in tasks] == ["review", "review"]
    assert dashboard._sequential_build is None
    assert "mark verified checklist items DONE" in dashboard._plan_status.text()
    history = developer_events.read_session_events(project, dashboard._developer_session_id)
    agent_events = [item for item in history if item["type"].startswith("agent.")]
    assert [item["type"] for item in agent_events].count("agent.started") == 2
    assert [item["type"] for item in agent_events].count("agent.finished") == 2
    assert all("request" not in item["data"] for item in agent_events)
    dashboard._sequential_wait_timer.stop()
    _stop_dashboard_animations(dashboard)
    dashboard._globe.stop_animation()
    dashboard.deleteLater()
    developer_workspace.untrust()
    _APP.processEvents()


def test_plan_approval_requires_at_least_one_executable_task(tmp_path):
    project = tmp_path / "empty-plan"
    project.mkdir()
    developer_workspace.untrust()
    dashboard = DeveloperDashboard(command_callback=lambda _request: None)
    dashboard.set_project(str(project))
    assert developer_workspace.trust(str(project))
    dashboard._plan_content.setPlainText(
        "# Plan\n## Requirements\nA complete plan with a meaningful goal.\n"
        "## Implementation Plan\nTasks will be added after discovery.\n")
    dashboard._approve_and_build()
    assert dashboard._current_plan_status == "draft"
    assert "at least one" in dashboard._plan_status.text()
    assert dashboard._sequential_build is None
    _stop_dashboard_animations(dashboard)
    dashboard._globe.stop_animation()
    dashboard.deleteLater()
    developer_workspace.untrust()
    _APP.processEvents()


def test_failed_sequential_task_blocks_later_tasks(tmp_path, monkeypatch):
    project = tmp_path / "failed-sequence"
    project.mkdir()
    audit = __import__("core.audit", fromlist=["record"])
    monkeypatch.setattr(audit, "record", lambda *args, **kwargs: "audit-test")
    sent = []
    sent_event = threading.Event()
    developer_workspace.untrust()
    dashboard = DeveloperDashboard(command_callback=lambda request: (sent.append(request), sent_event.set()))
    dashboard.set_project(str(project))
    assert developer_workspace.trust(str(project))
    dashboard._plan_content.setPlainText(
        "# Plan\n## Requirements\nSequential changes.\n\n"
        "## Implementation Plan\n"
        "1. Add first module. Files: first.py. Acceptance: file exists.\n"
        "2. Add second module. Files: second.py. Acceptance: file exists.\n")
    dashboard._approve_and_build()
    assert sent_event.wait(2)
    sequence = dashboard._sequential_build
    task = sequence["tasks"][0]
    started = max(time.time() + 0.01, sequence["awaiting_since"] + 0.01)
    dashboard.sync_agent_task_activity({
        "path": str(project), "started": started, "finished": None,
        "status": "writing", "files": {"first.py": {"state": "writing"}},
    })
    dashboard.sync_agent_task_activity({
        "path": str(project), "started": started,
        "finished": started + 1, "status": "finished with problems",
        "files": {"first.py": {"state": "done"}},
    })
    from core.developer.tasks import load_tasks
    tasks = load_tasks(project, dashboard._current_plan_id,
                       dashboard._plan_content.toPlainText())
    assert tasks[0]["status"] == "blocked"
    assert tasks[1]["status"] == "todo"
    assert dashboard._sequential_build is None
    assert len(sent) == 1
    dashboard._sequential_wait_timer.stop()
    _stop_dashboard_animations(dashboard)
    dashboard._globe.stop_animation()
    dashboard.deleteLater()
    developer_workspace.untrust()
    _APP.processEvents()


def test_sequential_build_batch_is_capped_at_eight(tmp_path, monkeypatch):
    project = tmp_path / "capped-sequence"
    project.mkdir()
    audit = __import__("core.audit", fromlist=["record"])
    monkeypatch.setattr(audit, "record", lambda *args, **kwargs: "audit-test")
    sent = []
    developer_workspace.untrust()
    dashboard = DeveloperDashboard(command_callback=sent.append)
    dashboard.set_project(str(project))
    assert developer_workspace.trust(str(project))
    lines = [f"{i}. Add module {i}. Files: module_{i}.py. Acceptance: module exists."
             for i in range(1, 11)]
    dashboard._plan_content.setPlainText(
        "# Plan\n## Requirements\nCreate ten modules.\n## Implementation Plan\n" +
        "\n".join(lines))
    dashboard._approve_and_build()
    assert dashboard._sequential_build["tasks"]
    assert len(dashboard._sequential_build["tasks"]) == 8
    assert dashboard._sequential_build["remaining_count"] == 2
    assert dashboard._sequential_wait_timer.isActive()
    dashboard._sequential_wait_timer.stop()
    _stop_dashboard_animations(dashboard)
    dashboard._globe.stop_animation()
    dashboard.deleteLater()
    developer_workspace.untrust()
    _APP.processEvents()


def test_stop_button_cancels_waiting_sequence_and_marks_task_blocked(tmp_path, monkeypatch):
    from core.developer.tasks import load_tasks
    project = tmp_path / "stopped-sequence"
    project.mkdir()
    audit = __import__("core.audit", fromlist=["record"])
    monkeypatch.setattr(audit, "record", lambda *args, **kwargs: "audit-test")
    sent_event = threading.Event()
    developer_workspace.untrust()
    dashboard = DeveloperDashboard(command_callback=lambda _request: sent_event.set())
    dashboard.set_project(str(project))
    assert developer_workspace.trust(str(project))
    dashboard._plan_content.setPlainText(
        "# Plan\n## Requirements\nA stopped build.\n## Implementation Plan\n"
        "1. Add module. Files: app.py. Acceptance: module exists.\n"
        "2. Add second module. Files: other.py. Acceptance: module exists.\n")
    dashboard._approve_and_build()
    assert sent_event.wait(2)
    assert dashboard._stop_agent_button.isEnabled()
    dashboard._stop_agent_button.click()
    tasks = load_tasks(project, dashboard._current_plan_id,
                       dashboard._plan_content.toPlainText())
    assert tasks[0]["status"] == "blocked"
    assert tasks[1]["status"] == "todo"
    assert dashboard._sequential_build is None
    assert not dashboard._sequential_wait_timer.isActive()
    _stop_dashboard_animations(dashboard)
    dashboard._globe.stop_animation()
    dashboard.deleteLater()
    developer_workspace.untrust()
    _APP.processEvents()


def test_inline_selection_actions_send_file_and_line_context_without_snippet(tmp_path, monkeypatch):
    project = tmp_path / "inline-selection"
    project.mkdir()
    source = project / "module.py"
    source.write_text("def total(items):\n    return sum(items)\n", encoding="utf-8")
    dashboard = DeveloperDashboard()
    dashboard.set_project(str(project))
    requests = []
    dashboard._ask = requests.append
    assert dashboard.open_file(str(source))
    cursor = dashboard._code_editor.textCursor()
    cursor.setPosition(0)
    cursor.setPosition(len(source.read_text(encoding="utf-8")), QTextCursor.MoveMode.KeepAnchor)
    dashboard._code_editor.setTextCursor(cursor)
    dashboard._explain_selection()
    assert requests and "module.py, lines 1-2" in requests[-1]
    assert "do not edit files" in requests[-1]
    assert "return sum(items)" not in requests[-1]

    dashboard._code_editor.appendPlainText("# unsaved")
    dashboard._explain_selection()
    assert len(requests) == 1
    assert "Save this file" in dashboard._editor_status.text()
    _stop_dashboard_animations(dashboard)
    dashboard._globe.stop_animation()
    dashboard.deleteLater()
    _APP.processEvents()


def test_inline_refactor_requires_build_plan_and_uses_diff_review_path(tmp_path, monkeypatch):
    project = tmp_path / "inline-refactor"
    project.mkdir()
    source = project / "module.py"
    source.write_text("def total(items):\n    return sum(items)\n", encoding="utf-8")
    audit = __import__("core.audit", fromlist=["record"])
    monkeypatch.setattr(audit, "record", lambda *args, **kwargs: "audit-test")
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(
        lambda *args, **kwargs: ("reduce complexity", True)))
    dashboard = DeveloperDashboard()
    dashboard.set_project(str(project))
    requests = []
    dashboard._ask = requests.append
    assert dashboard.open_file(str(source))
    cursor = dashboard._code_editor.textCursor()
    cursor.setPosition(0)
    cursor.setPosition(len(source.read_text(encoding="utf-8")), QTextCursor.MoveMode.KeepAnchor)
    dashboard._code_editor.setTextCursor(cursor)
    dashboard._refactor_selection()
    assert not requests
    assert "approved Build Mode plan" in dashboard._editor_status.text()

    assert developer_workspace.trust(str(project))
    dashboard._plan_content.setPlainText(
        "# Plan\n## Requirements\nRefactor the selected function.\n\n"
        "## Implementation Plan\n1. Refactor total. Files: module.py. "
        "Acceptance: behavior is preserved.\n")
    dashboard._approve_and_build()
    assert developer_workspace.can_build(str(project))
    dashboard._refactor_selection()
    assert requests and "module.py, lines 1-2" in requests[-1]
    assert "reduce complexity" in requests[-1]
    assert "checkpoint" in requests[-1]
    assert "return sum(items)" not in requests[-1]
    dashboard._edit_selection()
    assert "Requested change: reduce complexity" in requests[-1]
    assert "leave the diff for review" in requests[-1]
    _stop_dashboard_animations(dashboard)
    dashboard._globe.stop_animation()
    dashboard.deleteLater()
    developer_workspace.untrust()
    _APP.processEvents()


def test_dashboard_stop_button_terminates_project_process(tmp_path, monkeypatch):
    project = tmp_path / "long-running"
    project.mkdir()
    (project / "main.py").write_text("pass\n", encoding="utf-8")
    audit = __import__("core.audit", fromlist=["record"])
    monkeypatch.setattr(audit, "record", lambda *args, **kwargs: "audit-test")
    monkeypatch.setattr(
        QMessageBox, "warning",
        staticmethod(lambda *args, **kwargs: QMessageBox.StandardButton.Yes),
    )
    developer_workspace.untrust()
    dashboard = DeveloperDashboard()
    dashboard.set_project(str(project))
    assert developer_workspace.trust(str(project))
    plan = save_plan(project,
                     "# Plan\n## Requirements\nRun the stop fixture.\n"
                     "## Implementation Plan\n1. Run main.py. Estimate 1 minute. "
                     "Files: main.py. Acceptance: process stops cleanly.\n", "approved")
    assert developer_workspace.set_work_mode("build", plan["id"])
    dashboard._refresh_policy_controls()
    dashboard._update_run_controls()
    dashboard._run_command.setText(_command([
        sys.executable, "-c",
        "import time; print('stop-marker', flush=True); time.sleep(30)",
    ]))
    stopped = []
    loop = QEventLoop()
    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)

    def stop_when_started(stream, text):
        if "stop-marker" in text and not stopped:
            stopped.append(True)
            dashboard._stop_button.click()

    dashboard._process_runner.output.connect(stop_when_started)
    dashboard._process_runner.completed.connect(lambda *_: loop.quit())
    dashboard._request_project_run()
    timer.start(8000)
    loop.exec()
    timer.stop()
    assert stopped
    assert not dashboard._process_runner.is_running
    assert "Stop requested" in dashboard._terminal.toPlainText()

    _stop_dashboard_animations(dashboard)
    dashboard._globe.stop_animation()
    dashboard.deleteLater()
    developer_workspace.untrust()
    _APP.processEvents()


def test_dashboard_checkpoint_diff_can_restore_one_file(tmp_path, monkeypatch):
    project = tmp_path / "review-project"
    project.mkdir()
    source = project / "app.py"
    source.write_text("value = 'before'\n", encoding="utf-8")
    checkpoint = create_checkpoint(project, "before agent edit")
    source.write_text("value = 'after'\n", encoding="utf-8")
    audit = __import__("core.audit", fromlist=["record"])
    monkeypatch.setattr(audit, "record", lambda *args, **kwargs: "audit-test")
    monkeypatch.setattr(
        QMessageBox, "warning",
        staticmethod(lambda *args, **kwargs: QMessageBox.StandardButton.Yes),
    )
    developer_workspace.untrust()
    dashboard = DeveloperDashboard()
    dashboard.set_project(str(project))
    dashboard._refresh_checkpoints(select_latest=True)
    assert dashboard._checkpoint_combo.currentData() == checkpoint["id"]
    item = dashboard._change_tree.topLevelItem(0)
    assert item is not None
    dashboard._change_tree.setCurrentItem(item)
    assert "-value = 'before'" in dashboard._diff_view.toPlainText()
    assert "+value = 'after'" in dashboard._diff_view.toPlainText()
    dashboard._restore_selected_changes()
    assert source.read_text(encoding="utf-8") == "value = 'before'\n"
    from core import undo
    assert "restore selected" in undo.peek()
    assert "pre-restore contents" in undo.undo_last()
    assert source.read_text(encoding="utf-8") == "value = 'after'\n"
    undo.clear()

    _stop_dashboard_animations(dashboard)
    dashboard._globe.stop_animation()
    dashboard.deleteLater()
    _APP.processEvents()


def test_editing_an_approved_plan_revokes_build_access(tmp_path):
    project = tmp_path / "plan-project"
    project.mkdir()
    content = ("# Plan\n## Requirements\nSample project.\n"
               "## Implementation Plan\n1. Add app.py. Estimate 1 hour. "
               "Files: app.py. Acceptance: app starts.\n")
    plan = save_plan(project, content, "approved")
    developer_workspace.untrust()
    dashboard = DeveloperDashboard()
    dashboard.set_project(str(project))
    assert developer_workspace.trust(str(project))
    plan_index = dashboard._saved_plan_combo.findData(plan["id"])
    dashboard._load_saved_plan(plan_index)
    assert developer_workspace.can_build(str(project))
    dashboard._plan_content.appendPlainText("\nAdditional unreviewed requirement.")
    assert developer_workspace.work_mode() == "plan"
    assert not developer_workspace.can_build(str(project))

    _stop_dashboard_animations(dashboard)
    dashboard._globe.stop_animation()
    dashboard.deleteLater()
    developer_workspace.untrust()
    _APP.processEvents()


def test_editor_keeps_independent_dirty_state_across_file_tabs(tmp_path, monkeypatch):
    project = tmp_path / "multi-file"
    project.mkdir()
    first = project / "app.py"
    second = project / "helper.py"
    first.write_text("value = 1\n", encoding="utf-8")
    second.write_text("def helper():\n    return 2\n", encoding="utf-8")
    audit = __import__("core.audit", fromlist=["record"])
    monkeypatch.setattr(audit, "record", lambda *args, **kwargs: "audit-test")
    developer_workspace.untrust()
    dashboard = DeveloperDashboard()
    dashboard.set_project(str(project))
    assert developer_workspace.trust(str(project))
    dashboard._refresh_policy_controls()
    policy_control = dashboard._policy_controls["code_helper.run"]
    assert policy_control.isEnabled()
    policy_control.setCurrentIndex(policy_control.findData("deny"))
    from core.developer.policies import get_rule
    assert get_rule(project, "code_helper.run") == "deny"
    policy_control = dashboard._policy_controls["code_helper.run"]
    policy_control.setCurrentIndex(policy_control.findData("ask"))
    assert get_rule(project, "code_helper.run") == "ask"
    dashboard._plan_content.setPlainText(
        "# Plan\n## Requirements\nEdit the sample project.\n\n"
        "## Implementation Plan\n1. Update app.py. Estimate: 1 minute. "
        "Files: app.py. Acceptance: save source changes.\n")
    dashboard._approve_and_build()
    assert dashboard._plan_tasks.topLevelItemCount() == 1
    task_widget = dashboard._plan_tasks.itemWidget(dashboard._plan_tasks.topLevelItem(0), 1)
    assert task_widget is not None
    task_widget.setCurrentIndex(task_widget.findData("in_progress"))
    task_widget = dashboard._plan_tasks.itemWidget(dashboard._plan_tasks.topLevelItem(0), 1)
    assert task_widget.currentData() == "in_progress"

    assert dashboard.open_file(str(first))
    first_editor = dashboard._code_editor
    first_editor.setPlainText("value = 3\n")
    assert dashboard.open_file(str(second))
    second_editor = dashboard._code_editor
    assert second_editor is not first_editor
    assert dashboard._any_editor_dirty()
    dashboard._editor_tabs.setCurrentWidget(first_editor)
    assert dashboard._code_editor is first_editor
    assert first_editor.toPlainText() == "value = 3\n"
    assert dashboard._editor_tabs.tabText(dashboard._editor_tabs.indexOf(first_editor)) == "app.py *"
    assert dashboard._save_editor_file()
    assert first.read_text(encoding="utf-8") == "value = 3\n"
    assert not dashboard._editor_sessions[first_editor]["dirty"]
    assert not dashboard._editor_sessions[second_editor]["dirty"]
    assert dashboard._editor_tabs.tabText(dashboard._editor_tabs.indexOf(first_editor)) == "app.py"

    _stop_dashboard_animations(dashboard)
    dashboard._globe.stop_animation()
    dashboard.deleteLater()
    developer_workspace.untrust()
    _APP.processEvents()


def test_python_diagnostics_report_syntax_errors_and_jump_to_line(tmp_path):
    from gui.developer_dashboard import _python_diagnostics
    project = tmp_path / "diagnostics"
    project.mkdir()
    source = project / "broken.py"
    source.write_text("def broken(:\n    pass\n", encoding="utf-8")
    hidden = project / ".venv"
    hidden.mkdir()
    (hidden / "ignored.py").write_text("def broken(:\n", encoding="utf-8")

    findings = _python_diagnostics(str(project))
    assert len(findings) == 1
    assert findings[0]["path"] == str(source)
    assert findings[0]["line"] == 1

    developer_workspace.untrust()
    dashboard = DeveloperDashboard()
    dashboard.set_project(str(project))
    dashboard._show_diagnostics(str(project), findings)
    item = dashboard._problems.topLevelItem(0)
    assert item is not None
    dashboard._open_diagnostic(item, 0)
    assert dashboard._editor_path == source
    assert dashboard._code_editor.textCursor().blockNumber() == 0
    assert dashboard._diagnostics_status.text().startswith("1 problem")

    _stop_dashboard_animations(dashboard)
    dashboard._globe.stop_animation()
    dashboard.deleteLater()
    _APP.processEvents()


def test_project_file_actions_stay_inside_build_workspace(tmp_path, monkeypatch):
    from core import undo
    undo.clear()
    project = tmp_path / "file-actions"
    project.mkdir()
    audit = __import__("core.audit", fromlist=["record"])
    monkeypatch.setattr(audit, "record", lambda *args, **kwargs: "audit-test")
    names = iter([("new.py", True), ("renamed.py", True)])
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(
        lambda *args, **kwargs: next(names)))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes))
    developer_workspace.untrust()
    dashboard = DeveloperDashboard()
    dashboard.set_project(str(project))
    assert developer_workspace.trust(str(project))
    dashboard._plan_content.setPlainText(
        "# Plan\n## Requirements\nManage a project file.\n\n"
        "## Implementation Plan\n1. Add a source file. Estimate: 1 minute. "
        "Files: new.py. Acceptance: file can be edited.\n")
    dashboard._approve_and_build()

    dashboard._create_project_file()
    created = project / "new.py"
    assert created.is_file()
    assert dashboard._editor_path == created
    dashboard._selected_file = str(created)
    dashboard._rename_project_file()
    renamed = project / "renamed.py"
    assert renamed.is_file() and not created.exists()
    dashboard._selected_file = str(renamed)
    dashboard._delete_project_file()
    assert not renamed.exists()
    assert "Restored deleted" in undo.undo_last()
    assert renamed.is_file()
    assert "Renamed" in undo.undo_last()
    assert created.is_file() and not renamed.exists()
    assert "Removed the unchanged new file" in undo.undo_last()
    assert not created.exists()
    undo.clear()

    _stop_dashboard_animations(dashboard)
    dashboard._globe.stop_animation()
    dashboard.deleteLater()
    developer_workspace.untrust()
    _APP.processEvents()


def test_agent_file_activity_updates_task_without_claiming_verification(tmp_path):
    project = tmp_path / "task-progress"
    project.mkdir()
    content = ("# Plan\n## Requirements\nAdd a sample.\n"
               "## Implementation Plan\n1. Create app entry. Estimate: 1 minute. "
               "Files: app.py. Acceptance: app starts.\n")
    plan = save_plan(project, content, "approved")
    developer_workspace.untrust()
    dashboard = DeveloperDashboard()
    dashboard.set_project(str(project))
    assert developer_workspace.trust(str(project))
    dashboard._load_saved_plan(dashboard._saved_plan_combo.findData(plan["id"]))
    task = dashboard._plan_tasks.topLevelItem(0)
    assert task is not None
    job = {"path": str(project), "status": "writing", "finished": None,
           "files": {"app.py": {"state": "writing"}}}
    dashboard.sync_agent_task_activity(job)
    control = dashboard._plan_tasks.itemWidget(dashboard._plan_tasks.topLevelItem(0), 1)
    assert control.currentData() == "in_progress"
    job.update(status="done", finished=1.0, files={"app.py": {"state": "done"}})
    dashboard.sync_agent_task_activity(job)
    control = dashboard._plan_tasks.itemWidget(dashboard._plan_tasks.topLevelItem(0), 1)
    assert control.currentData() == "review"
    assert "verify its acceptance criteria" in dashboard._plan_task_summary.text()
    _stop_dashboard_animations(dashboard)
    dashboard._globe.stop_animation()
    dashboard.deleteLater()
    developer_workspace.untrust()
    _APP.processEvents()


def test_preview_detection_accepts_only_localhost_urls():
    developer_workspace.untrust()
    dashboard = DeveloperDashboard()
    dashboard._handle_project_output("stdout", "Server ready at https://example.com:3000\n")
    assert not dashboard._preview_url
    dashboard._handle_project_output("stdout", "Local: http://localhost:5173/\n")
    assert dashboard._preview_url == "http://127.0.0.1:5173"
    assert dashboard._preview_button.isEnabled()
    dashboard._preview_url = ""
    dashboard._handle_project_output("stdout", "http://127.0.0.1:99999\n")
    assert not dashboard._preview_url
    _stop_dashboard_animations(dashboard)
    dashboard._globe.stop_animation()
    dashboard.deleteLater()
    _APP.processEvents()


def test_slash_undo_does_not_reverse_an_unrelated_app_action():
    from core import undo
    undo.clear()
    touched = []
    undo.push_undo("unrelated desktop action", lambda: touched.append(True) or "reversed")
    developer_workspace.untrust()
    dashboard = DeveloperDashboard()
    assert dashboard._run_slash_command("/undo")
    assert not touched
    assert undo.peek() == "unrelated desktop action"
    assert dashboard._run_slash_command("/help")
    assert not dashboard._run_slash_command("/custom")
    undo.clear()
    _stop_dashboard_animations(dashboard)
    dashboard._globe.stop_animation()
    dashboard.deleteLater()
    _APP.processEvents()


def test_session_feed_filters_and_exports_redacted_records(tmp_path, monkeypatch):
    project = tmp_path / "feed-project"
    project.mkdir()
    export_path = tmp_path / "session.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(
        lambda *args, **kwargs: (str(export_path), "JSON files (*.json)")))
    developer_workspace.untrust()
    dashboard = DeveloperDashboard()
    dashboard.set_project(str(project))
    developer_events.emit("process.error", dashboard._developer_session_id,
                          str(project), message="private output", code=2)
    dashboard._refresh_session_feed()
    assert dashboard._session_feed.topLevelItemCount() >= 3
    dashboard._session_search.setText("process.error")
    visible = [dashboard._session_feed.topLevelItem(i).isHidden()
               for i in range(dashboard._session_feed.topLevelItemCount())]
    assert visible.count(False) == 1
    dashboard._session_replay_next.click()
    assert "REPLAY · 1/1 · process.error" in dashboard._session_replay_status.text()
    assert dashboard._session_feed.currentItem().text(1) == "process.error"
    dashboard._session_search.clear()
    dashboard._export_session_feed()
    exported = export_path.read_text(encoding="utf-8")
    assert "process.error" in exported
    assert "private output" not in exported
    _stop_dashboard_animations(dashboard)
    dashboard._globe.stop_animation()
    dashboard.deleteLater()
    _APP.processEvents()


def test_dev_agent_stop_request_cancels_at_a_safe_boundary(tmp_path):
    import threading
    import time
    from actions import dev_agent
    started = threading.Event()
    dev_agent._job_cancel.clear()
    assert dev_agent._job_lock.acquire(blocking=False)
    dev_agent._new_job(tmp_path, "test-model", "test cooperative cancellation", None)

    def cancellable_job():
        started.set()
        while not dev_agent._job_cancel.wait(0.01):
            pass
        dev_agent._check_job_cancelled()

    dev_agent._run_job(cancellable_job, "cancel-test", "test-model")
    assert started.wait(2)
    assert dev_agent.cancel_current_job()
    deadline = time.monotonic() + 3
    while dev_agent._job_snapshot().get("status") != "cancelled" and time.monotonic() < deadline:
        time.sleep(0.01)
    job = dev_agent._job_snapshot()
    assert job["status"] == "cancelled"
    assert "checkpoint" in job["result"]

