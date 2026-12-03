import json
from pathlib import Path

from core.approval import ApprovalPolicy, requires_approval, set_external_read_active
from core.config_schema import validate_config, migrate_config
from core.file_scope import is_allowed
from core.modes import list_modes, get_mode
from core.outcome import done, failed, unverified
from core.planner import build_plan, verify_step
from core import semantic_memory, transcripts
from core.plugin_loader import discover_plugins


def test_outcome_contract():
    assert done("test", verified=True).startswith("status=done ")
    assert failed("test", "missing").startswith("status=failed ")
    assert unverified("test", "unknown").startswith("status=unverified ")


def test_config_migration_and_validation():
    clean, errors = validate_config({})
    assert clean["schema_version"] == 2
    assert migrate_config({}, 1)["schema_version"] == 2
    assert isinstance(errors, list)


def test_gemini_key_migrates_and_remains_available(tmp_path, monkeypatch):
    from core import gemini, secrets_manager
    from memory import config_manager

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    config_file = config_dir / "api_keys.json"
    config_file.write_text(
        json.dumps({"gemini_api_key": "test-key-not-real", "assistant_name": "Test"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(config_manager, "CONFIG_DIR", config_dir)
    monkeypatch.setattr(config_manager, "CONFIG_FILE", config_file)
    monkeypatch.setattr(secrets_manager, "_CONFIG_DIR", config_dir)
    monkeypatch.setattr(secrets_manager, "_VAULT_FILE", config_dir / "secrets.enc")
    monkeypatch.setattr(secrets_manager, "_KEYFILE", config_dir / "secrets.key")
    monkeypatch.setattr(secrets_manager, "_MIGRATED_FLAG", config_dir / ".secrets_migrated")
    monkeypatch.setattr(secrets_manager, "_keyring", lambda: None)
    monkeypatch.setattr(gemini, "_cached_key", None)

    assert config_manager.get_gemini_key() == "test-key-not-real"
    assert gemini.api_key(refresh=True) == "test-key-not-real"
    assert "gemini_api_key" not in json.loads(config_file.read_text(encoding="utf-8"))

    config_manager.save_api_keys("replacement-test-key")
    assert config_manager.get_gemini_key() == "replacement-test-key"
    assert gemini.api_key(refresh=True) == "replacement-test-key"
    assert "gemini_api_key" not in json.loads(config_file.read_text(encoding="utf-8"))


def test_external_read_increases_tier():
    set_external_read_active(False)
    assert requires_approval("read_only", "PARANOID") is False
    set_external_read_active(True)
    assert requires_approval("reversible_write", "BALANCED") is True
    set_external_read_active(False)


def test_modes_exist():
    modes = {m["slug"] for m in list_modes()}
    assert "assistant" in modes
    assert "coding" in modes
    assert "privacy" in modes
    assert "developer" in modes
    assert get_mode("coding") is not None


def test_builtin_modes_work_without_markdown_definitions():
    from core import modes as mode_registry

    assert mode_registry.get_mode("developer")["prompt"]
    assert mode_registry.switch_mode("developer")
    assert mode_registry.current_mode() == "developer"
    assert mode_registry.switch_mode("assistant")


def test_builtin_agent_profiles_work_without_markdown_definitions(tmp_path):
    from core.tasks.agents import load

    profiles = load([tmp_path], log=lambda _message: None)
    assert {"general", "researcher", "developer_debugger", "code_reviewer"} <= set(profiles)
    assert profiles["researcher"].mode == "research"
    assert profiles["researcher"].tools


def test_memory_round_trip(tmp_path, monkeypatch):
    semantic_memory._path = tmp_path / "memory.sqlite3"
    row = semantic_memory.remember("purple batteries", "test")
    assert row > 0
    assert any(r["text"] == "purple batteries" for r in semantic_memory.search("purple"))
    assert semantic_memory.forget("purple") == 1


def test_transcript_round_trip(tmp_path, monkeypatch):
    transcripts._path = tmp_path / "transcripts.sqlite3"
    transcripts.add("user", "buy milk tomorrow")
    assert any("milk" in r["text"] for r in transcripts.search("milk"))


def test_planner_verification():
    plan = build_plan(["inspect", "apply"])
    assert verify_step(plan[0], lambda step: step.name == "inspect")
    assert plan[0].verified


def test_plugins_discover_and_all_have_metadata(tmp_path):
    # The real app plugin directory is the small, authoritative discovery check.
    real = Path(__file__).resolve().parent.parent / "plugins"
    registry = discover_plugins(real, set(), logger=lambda _m: None)
    assert registry.has("system_shell")
    assert registry.has("process_manager")
    assert registry.has("file_index_search")
    assert registry.has("jarvis_desktop")
    assert len(registry.list_for_ui()) >= 30


def test_kill_switch():
    from core import kill_switch
    kill_switch.engage()
    assert kill_switch.is_engaged()
    kill_switch.rearm()
    assert not kill_switch.is_engaged()
