"""Persistence and enforcement tests for Developer Mode plan approval."""
from __future__ import annotations

from core import developer_workspace, modes
from core.developer.plans import get_plan, list_plans, save_plan


_PLAN = ("# Sample Plan\n## Requirements\nA small sample app.\n"
         "## Implementation Plan\n1. Update app.py. Estimate: 1 hour. "
         "Files: app.py. Acceptance: app prints a result.\n")


def test_plans_are_saved_as_project_local_markdown(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    draft = save_plan(project, _PLAN, "draft")
    path = project / ".jarvis" / "plans" / f"{draft['id']}.md"
    assert path.is_file()
    assert "## Requirements" in path.read_text(encoding="utf-8")
    approved = save_plan(project, _PLAN, "approved", draft["id"])
    assert approved["id"] == draft["id"]
    assert get_plan(project, draft["id"])["status"] == "approved"
    assert len(list_plans(project)) == 1


def test_build_mode_requires_trust_and_an_approved_project_plan(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    previous_mode = modes.current_mode()
    developer_workspace.select(str(project))
    try:
        assert not developer_workspace.can_build(str(project))
        assert developer_workspace.trust(str(project))
        assert not developer_workspace.can_build(str(project))
        plan = save_plan(project, _PLAN, "draft")
        assert not developer_workspace.set_work_mode("build", plan["id"])
        plan = save_plan(project, _PLAN, "approved", plan["id"])
        assert developer_workspace.set_work_mode("build", plan["id"])
        assert developer_workspace.can_build(str(project))
        assert not developer_workspace.can_build(str(project / "other"))
        assert developer_workspace.set_work_mode("review", plan["id"])
        assert not developer_workspace.can_build(str(project))
        assert not developer_workspace.set_work_mode("auto", plan["id"])
    finally:
        modes.switch_mode(previous_mode)
        developer_workspace.untrust()


def test_code_helper_write_guard_blocks_unapproved_plan(tmp_path):
    from actions.code_helper import _developer_guard

    project = tmp_path / "project"
    project.mkdir()
    source = project / "app.py"
    source.write_text("print('ok')\n", encoding="utf-8")
    previous_mode = modes.current_mode()
    developer_workspace.select(str(project))
    assert developer_workspace.trust(str(project))
    try:
        modes.switch_mode("developer")
        blocked = _developer_guard("edit", str(source), "", "python")
        assert blocked and "Approve & Build" in blocked
        plan = save_plan(project, _PLAN, "approved")
        assert developer_workspace.set_work_mode("build", plan["id"])
        assert _developer_guard("edit", str(source), "", "python") is None
    finally:
        modes.switch_mode(previous_mode)
        developer_workspace.untrust()
