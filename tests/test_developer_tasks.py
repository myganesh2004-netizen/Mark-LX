"""Persistent checklist state remains scoped to an approved plan file."""
import pytest

from core.developer.plans import save_plan
from core.developer.tasks import load_tasks, parse_tasks, set_task_status

PLAN = """# Plan
## Requirements
A sample.
## Implementation Plan
### Milestone 1
1. Create app entry point. Estimate: 20 minutes. Files: `app.py`. Acceptance: it starts.
2. [ ] Add tests. Estimate: 10 minutes. Files: tests/test_app.py. Acceptance: tests pass.
## Risks
None.
"""


def test_parse_plan_tasks_and_persist_status(tmp_path):
    plan = save_plan(tmp_path, PLAN, "approved")
    tasks = load_tasks(tmp_path, plan["id"], PLAN)
    assert len(tasks) == 2
    assert tasks[0]["title"].startswith("Create app entry point")
    assert tasks[1]["status"] == "todo"
    updated = set_task_status(tmp_path, plan["id"], PLAN, tasks[0]["id"], "in_progress")
    assert updated["status"] == "in_progress"
    assert load_tasks(tmp_path, plan["id"], PLAN)[0]["status"] == "in_progress"
    assert list((tmp_path / ".jarvis" / "plans").glob("*.tasks.json"))


def test_task_state_rejects_unknown_tasks_and_statuses(tmp_path):
    plan = save_plan(tmp_path, PLAN, "draft")
    with pytest.raises(ValueError, match="task is not part"):
        set_task_status(tmp_path, plan["id"], PLAN, "missing", "done")
    task_id = parse_tasks(PLAN)[0]["id"]
    with pytest.raises(ValueError, match="invalid task status"):
        set_task_status(tmp_path, plan["id"], PLAN, task_id, "delete_project")
