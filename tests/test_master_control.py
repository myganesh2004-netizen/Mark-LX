from types import SimpleNamespace

from PIL import Image

from core.master_control import MasterControlSession, SessionState


class Clock:
    def __init__(self):
        self.value = 100.0

    def __call__(self):
        return self.value


def test_session_requires_explicit_approval_and_enforces_state():
    clock = Clock()
    session = MasterControlSession(idle_timeout_s=60, clock=clock)

    assert session.snapshot().state == SessionState.INACTIVE
    assert session.begin_activation()[0]
    assert session.snapshot().state == SessionState.ACTIVATION_PENDING
    assert session.authorize("input") is False
    assert session.finish_activation(False)[0] is False
    assert session.snapshot().state == SessionState.STOPPED

    assert session.begin_activation()[0]
    active, _ = session.finish_activation(True, {"input", "screen_observe"})
    assert active
    assert session.snapshot().state == SessionState.ACTIVE
    assert session.authorize("input")
    assert not session.authorize("terminal")


def test_pause_resume_exit_and_expiration_revoke_scopes():
    clock = Clock()
    session = MasterControlSession(idle_timeout_s=10, clock=clock)
    assert session.begin_activation()[0]
    assert session.finish_activation(True)[0]

    assert session.pause()[0]
    assert session.snapshot().state == SessionState.PAUSED
    assert not session.authorize("screen_observe")
    assert session.resume()[0]
    assert session.authorize("screen_observe")

    clock.value += 11
    assert session.snapshot().state == SessionState.EXPIRED
    assert not session.authorize("input")
    assert session.snapshot().permissions == ()

    assert session.begin_activation()[0]
    assert session.finish_activation(True)[0]
    assert session.stop("emergency stop")[0]
    assert session.snapshot().state == SessionState.STOPPED
    assert session.snapshot().permissions == ()


def test_activation_rejects_unknown_permission_scopes():
    session = MasterControlSession()
    assert session.begin_activation()[0]
    active, message = session.finish_activation(True, {"admin_everything"})
    assert not active
    assert "Unknown" in message
    assert session.snapshot().state == SessionState.STOPPED


def test_observer_requires_scope_and_only_emits_changed_frames():
    from services.master_control_observer import ScreenObserver

    clock = Clock()
    session = MasterControlSession(idle_timeout_s=60, clock=clock)
    images = [Image.new("RGB", (160, 90), "black"),
              Image.new("RGB", (160, 90), "black"),
              Image.new("RGB", (160, 90), "orange")]
    inspected = []
    frames = []

    def capture():
        return images.pop(0), {"left": 0, "top": 0, "width": 160, "height": 90}, 1.0

    observer = ScreenObserver(
        session=session, on_frame=frames.append, capture_fn=capture,
        foreground_fn=lambda: {"app": "notepad.exe", "title": "Notes", "pid": 42},
        inspect_fn=lambda: inspected.append(True) or SimpleNamespace(
            source="uia", elements=[1, 2], degraded=False, reason=""),
        platform_name="Windows",
    )
    try:
        observer._capture_once()
        assert False, "capture should require an active session"
    except PermissionError:
        pass

    assert session.begin_activation()[0]
    assert session.finish_activation(True, {"screen_observe"})[0]
    first = observer._capture_once()
    second = observer._capture_once()
    third = observer._capture_once()
    assert first["changed"] is True
    assert second["changed"] is False
    assert third["changed"] is True
    assert len(inspected) == 2
    assert frames[0]["frame_bytes"]
    assert frames[1]["frame_bytes"] is None
    assert frames[0]["screen_size"] == [160, 90]


def test_observer_exclusion_skips_pixel_capture_and_clears_preview():
    from services.master_control_observer import ScreenObserver

    session = MasterControlSession()
    assert session.begin_activation()[0]
    assert session.finish_activation(True, {"screen_observe"})[0]
    captures = []
    frames = []
    observer = ScreenObserver(
        session=session, on_frame=frames.append,
        capture_fn=lambda: captures.append(True),
        foreground_fn=lambda: {"app": "chrome.exe", "title": "Banking - Chrome", "pid": 19},
        inspect_fn=lambda: None, platform_name="Windows",
    )
    observer.set_exclusions(["chrome"])
    result = observer._capture_once()
    assert result["excluded"] is True
    assert result["excluded_pattern"] == "chrome"
    assert captures == []
    assert frames[0]["frame_bytes"] == b""


def test_observer_refuses_unsupported_platform():
    from services.master_control_observer import ScreenObserver

    session = MasterControlSession()
    assert session.begin_activation()[0]
    assert session.finish_activation(True)[0]
    observer = ScreenObserver(session=session, platform_name="Linux")
    started, message = observer.start()
    assert not started
    assert "Windows only" in message


def test_registered_desktop_tools_obey_active_session_scopes(monkeypatch):
    import core.master_control as control

    session = MasterControlSession()
    monkeypatch.setattr(control, "session", session)
    assert control.authorize_tool_call("computer_control") is None
    assert session.begin_activation()[0]
    assert session.finish_activation(True, {"screen_observe"})[0]
    assert "input" in control.authorize_tool_call("computer_control")
    assert control.authorize_tool_call("ocr_screen") is None
    assert session.pause()[0]
    assert "paused" in control.authorize_tool_call("ocr_screen")


def test_master_control_action_is_discoverable():
    from core.action_loader import discover_actions
    from pathlib import Path

    registry = discover_actions(Path(__file__).resolve().parents[1] / "actions",
                                logger=lambda _message: None)
    assert registry.has("master_control")
    assert "emergency_stop" in registry.get_tool_declarations()[
        next(i for i, item in enumerate(registry.get_tool_declarations())
             if item["name"] == "master_control")
    ]["parameters"]["properties"]["action"]["enum"]
