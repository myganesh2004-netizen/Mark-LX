import io
import json
import base64
import wave

import pytest

from plugins.smartphone_access.connection_manager import PhoneConnection, _is_lan_address
from plugins.smartphone_access.plugin import PLUGIN, dispatch_mobile_approval, handle_approval_response


def test_phone_protocol_reads_screen_frames_larger_than_old_limit():
    payload = {"type": "screen_frame", "data": "a" * 100_000}
    frame = PhoneConnection.__new__(PhoneConnection)._read(io.BytesIO(json.dumps(payload).encode() + b"\n"))
    assert frame["type"] == "screen_frame"
    assert len(frame["data"]) == 100_000


def test_phone_protocol_rejects_oversized_and_unterminated_frames():
    connection = PhoneConnection.__new__(PhoneConnection)
    with pytest.raises(ValueError, match="too large"):
        connection._read(io.BytesIO(b"x" * 2_097_153))
    with pytest.raises(ValueError, match="too large"):
        connection._read(io.BytesIO(b'{"type":"status"}'))


def test_pairing_accepts_private_lan_addresses_only():
    assert _is_lan_address("192.168.1.20")
    assert _is_lan_address("10.0.0.8")
    assert not _is_lan_address("127.0.0.1")
    assert not _is_lan_address("169.254.1.2")
    assert not _is_lan_address("8.8.8.8")


def test_companion_tool_exposes_screen_share_control_and_inline_replies():
    actions = PLUGIN["parameters"]["properties"]["action"]["enum"]
    assert {
        "start_screen_share", "stop_screen_share", "start_microphone", "stop_microphone",
        "start_camera", "stop_camera", "start_microphone", "stop_microphone", "set_busy_mode",
        "analyze_phone_screen", "reply_notification", "tap", "swipe",
        "wake_screen",
    } <= set(actions)


def test_phone_microphone_audio_is_transcribed_and_submitted(monkeypatch):
    from core import gemini
    from plugins.smartphone_access.plugin import _transcribe_phone_audio

    captured = {}

    def fake_text(contents, **kwargs):
        captured["mime"] = contents[1]["inline_data"]["mime_type"]
        captured["audio"] = base64.b64decode(contents[1]["inline_data"]["data"])
        return "Turn on the hallway lights"

    monkeypatch.setattr(gemini, "text", fake_text)

    class Player:
        submitted = None

        def submit_text_command(self, text):
            self.submitted = text
            return True

    player = Player()
    _transcribe_phone_audio(player, b"\x01\x00" * 16_000)
    assert captured["mime"] == "audio/wav"
    with wave.open(io.BytesIO(captured["audio"]), "rb") as audio:
        assert audio.getframerate() == 16_000
        assert audio.getnchannels() == 1
    assert player.submitted == "Phone microphone: Turn on the hallway lights"


def test_smartphone_notification_approval_flow(monkeypatch):
    captured_commands = []
    
    class MockConnection:
        connected = True
        def command(self, cmd, args):
            captured_commands.append((cmd, args))
            return True

    from plugins import smartphone_access
    monkeypatch.setattr(smartphone_access, "_connection", MockConnection())
    
    resolved_id = None
    resolved_result = None
    
    def mock_resolve(rid, approved):
        nonlocal resolved_id, resolved_result
        resolved_id = rid
        resolved_result = approved

    monkeypatch.setattr("core.approval.resolve_approval", mock_resolve)
    
    # Test Dispatch
    dispatched = dispatch_mobile_approval("test_tool", "R2", "Delete all files?")
    assert dispatched is True
    assert captured_commands[0][0] == "send_approval_request"
    assert captured_commands[0][1]["tool_name"] == "test_tool"

    # Test Response Handling
    handle_approval_response({"approval_id": "req-123", "approved": True})
    assert resolved_id == "req-123"
    assert resolved_result is True
