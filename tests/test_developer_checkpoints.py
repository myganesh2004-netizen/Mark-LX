"""Project checkpoint capture, diff, and selected-file restore tests."""
from __future__ import annotations

import pytest

from core.developer.checkpoints import (
    changed_files, create_checkpoint, list_checkpoints, mark_reviewed,
    restore_files, unified_diff,
)


def test_checkpoint_diff_and_restore_selected_files(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    source = project / "app.py"
    removed = project / "old.py"
    source.write_text("value = 1\n", encoding="utf-8")
    removed.write_text("print('keep')\n", encoding="utf-8")
    (project / ".env").write_text("API_KEY=never-copy-this\n", encoding="utf-8")
    (project / "secret.pem").write_text("private key\n", encoding="utf-8")
    (project / "binary.dat").write_bytes(b"\x00\xffprivate")

    checkpoint = create_checkpoint(project, "before edit")
    assert checkpoint["files"] == 2
    source.write_text("value = 2\n", encoding="utf-8")
    removed.unlink()
    (project / "new.py").write_text("print('new')\n", encoding="utf-8")

    changes = {item["path"]: item["kind"]
               for item in changed_files(project, checkpoint["id"])}
    assert changes == {"app.py": "modified", "new.py": "created", "old.py": "deleted"}
    assert "-value = 1" in unified_diff(project, checkpoint["id"], "app.py")
    assert "+value = 2" in unified_diff(project, checkpoint["id"], "app.py")
    assert mark_reviewed(project, checkpoint["id"], ["app.py"]) == ["app.py"]
    reviewed = {item["path"]: item["reviewed"]
                for item in changed_files(project, checkpoint["id"])}
    assert reviewed["app.py"] is True and reviewed["new.py"] is False
    restored = restore_files(project, checkpoint["id"], ["app.py", "old.py", "new.py"])
    assert set(restored) == {"app.py", "old.py", "new.py"}
    assert source.read_text(encoding="utf-8") == "value = 1\n"
    assert removed.read_text(encoding="utf-8") == "print('keep')\n"
    assert not (project / "new.py").exists()
    assert list_checkpoints(project)[0]["id"] == checkpoint["id"]


def test_checkpoint_restore_rejects_path_traversal(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    checkpoint = create_checkpoint(project)
    try:
        restore_files(project, checkpoint["id"], ["../outside.txt"])
    except ValueError as exc:
        assert "escapes" in str(exc)
    else:
        raise AssertionError("path traversal was accepted")


def test_code_helper_requires_checkpoint_for_developer_writes(tmp_path):
    from core import developer_workspace, modes
    from core.developer.plans import save_plan
    from actions.code_helper import _checkpoint_before_developer_change

    project = tmp_path / "trusted-project"
    project.mkdir()
    (project / "app.py").write_text("print('before')\n", encoding="utf-8")
    prior_mode = modes.current_mode()
    developer_workspace.select(str(project))
    assert developer_workspace.trust(str(project))
    plan = save_plan(project, "# Plan\n## Requirements\nFeature request.\n"
                     "## Implementation Plan\n1. Update app.py. Estimate 1 hour. "
                     "Files: app.py. Acceptance: output is correct.\n", "approved")
    assert developer_workspace.set_work_mode("build", plan["id"])
    messages = []

    class Player:
        def write_log(self, message):
            messages.append(message)

    try:
        modes.switch_mode("developer")
        assert _checkpoint_before_developer_change("edit", True, Player()) is None
        checkpoints = list_checkpoints(project)
        assert len(checkpoints) == 1
        assert "CHECKPOINT created" in messages[-1]
    finally:
        modes.switch_mode(prior_mode)
        developer_workspace.untrust()


def test_dev_agent_checkpoints_before_a_trusted_improve_job(tmp_path, monkeypatch):
    from core import developer_workspace, modes
    from core.developer.plans import save_plan
    from actions import dev_agent

    project = tmp_path / "agent-project"
    project.mkdir()
    (project / "app.py").write_text("print('before')\n", encoding="utf-8")
    prior_mode = modes.current_mode()
    developer_workspace.select(str(project))
    assert developer_workspace.trust(str(project))
    plan = save_plan(project, "# Plan\n## Requirements\nFeature request.\n"
                     "## Implementation Plan\n1. Update app.py. Estimate 1 hour. "
                     "Files: app.py. Acceptance: output is correct.\n", "approved")
    assert developer_workspace.set_work_mode("build", plan["id"])
    messages = []

    class Player:
        def write_log(self, message):
            messages.append(message)

    monkeypatch.setattr(dev_agent, "_resolve_folder", lambda _raw: project)
    monkeypatch.setattr(dev_agent, "_refusal", lambda _folder: "")
    monkeypatch.setattr(dev_agent, "_coding_provider", lambda: "mock")
    monkeypatch.setattr(dev_agent, "_new_job", lambda *args, **kwargs: None)

    def start_without_model(job, name, who, speak=None, player=None):
        dev_agent._job_lock.release()
        return "job-started"

    monkeypatch.setattr(dev_agent, "_run_job", start_without_model)
    try:
        modes.switch_mode("developer")
        assert dev_agent._start_improve(str(project), "make a harmless change",
                                        player=Player()) == "job-started"
        assert len(list_checkpoints(project)) == 1
        assert any("CHECKPOINT created" in line for line in messages)
    finally:
        if dev_agent._job_lock.locked():
            dev_agent._job_lock.release()
        modes.switch_mode(prior_mode)
        developer_workspace.untrust()


def test_developer_build_skips_unapproved_install_and_execution(tmp_path, monkeypatch):
    from actions import dev_agent
    project_root = tmp_path / "projects"
    project_root.mkdir()
    monkeypatch.setattr(dev_agent, "PROJECTS_DIR", project_root)
    monkeypatch.setattr(dev_agent, "_coding_provider", lambda: "test-model")
    monkeypatch.setattr(dev_agent, "_plan_project", lambda *_: {
        "project_name": "sample", "files": [{"path": "main.py", "description": "entry"}],
        "entry_point": "main.py", "run_command": "python main.py",
        "dependencies": ["example-package"],
    })
    def write_file(*, file_info, project_dir, **_kwargs):
        target = project_dir / file_info["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("print('generated')\n", encoding="utf-8")
        return target.read_text(encoding="utf-8")
    monkeypatch.setattr(dev_agent, "_write_file", write_file)
    monkeypatch.setattr(dev_agent, "_install_dependencies",
                        lambda *_: pytest.fail("must not auto-install in Developer Mode"))
    monkeypatch.setattr(dev_agent, "_run_project",
                        lambda *_args, **_kwargs: pytest.fail("must not auto-run in Developer Mode"))
    dev_agent._job_cancel.clear()
    result = dev_agent._build_project("sample app", "python", "sample", 5,
                                      allow_install=False, allow_execution=False)
    assert (project_root / "sample" / "main.py").is_file()
    assert "did not install dependencies or run project code" in result
