from __future__ import annotations

from core.developer.commands import get_command, list_commands, render_prompt


def test_project_commands_load_and_render_only_explicit_input_slot(tmp_path):
    project = tmp_path / "sample"
    commands = project / ".jarvis" / "commands"
    commands.mkdir(parents=True)
    (commands / "review-security.md").write_text(
        "---\ntitle: Security review\neffects: read files, return findings\n---\n"
        "Review the project for security issues. Focus on {{input}}.", encoding="utf-8")
    (commands / "bad name.md").write_text("ignored", encoding="utf-8")
    loaded = list_commands(project)
    assert [row["name"] for row in loaded] == ["review-security"]
    command = get_command(project, "/review-security")
    assert command is not None
    assert render_prompt(command, "auth and session handling") == (
        "Review the project for security issues. Focus on auth and session handling.")


def test_commands_never_evaluate_template_expressions(tmp_path):
    project = tmp_path / "sample"
    commands = project / ".jarvis" / "commands"
    commands.mkdir(parents=True)
    (commands / "explain.md").write_text(
        "---\ntitle: Explain\neffects: read files\n---\n"
        "Explain {{input}} and leave {{arbitrary_code}} unchanged.", encoding="utf-8")
    command = get_command(project, "explain")
    assert command is not None
    assert render_prompt(command, "main.py") == (
        "Explain main.py and leave {{arbitrary_code}} unchanged.")


def test_command_path_and_malformed_header_are_rejected(tmp_path):
    project = tmp_path / "sample"
    commands = project / ".jarvis" / "commands"
    commands.mkdir(parents=True)
    (commands / "valid.md").write_text("No header", encoding="utf-8")
    assert list_commands(project) == []
    assert get_command(project, "../outside") is None


def test_custom_commands_are_empty_until_project_directory_exists(tmp_path):
    project = tmp_path / "empty"
    project.mkdir()
    assert list_commands(project) == []


def test_python_check_presets_create_reviewable_direct_commands(tmp_path):
    from core.developer.checks import command_for

    project = tmp_path / "python-project"
    project.mkdir()
    (project / "test_sample.py").write_text("def test_ok(): assert True\n", encoding="utf-8")
    test = command_for(project, "test")
    lint = command_for(project, "lint")
    formatter = command_for(project, "format")
    typecheck = command_for(project, "typecheck")
    assert "pytest" in test or "unittest" in test
    assert "-m ruff check ." in lint
    assert "-m ruff format ." in formatter
    assert "-m mypy ." in typecheck


def test_check_command_effects_classify_tests_and_format_mutations():
    from gui.developer_dashboard import _project_command_effects

    assert "project.test" in _project_command_effects(
        r"C:\Python\python.exe -m pytest -q")
    assert "project.test" in _project_command_effects(
        r"C:\Python\python.exe -m mypy .")
    assert "project.test" in _project_command_effects(
        r'"C:\Program Files\Python\python.exe" -m pytest -q')
    assert "project.format" in _project_command_effects(
        r"C:\Python\python.exe -m ruff format .")


def test_project_search_returns_source_matches_and_skips_sensitive_or_generated_files(tmp_path):
    from gui.developer_dashboard import _search_project_files

    project = tmp_path / "sample"
    (project / "src").mkdir(parents=True)
    (project / "node_modules" / "package").mkdir(parents=True)
    (project / ".jarvis").mkdir()
    (project / "src" / "app.py").write_text(
        "def run():\n    return 'needle value'\n", encoding="utf-8")
    (project / ".env").write_text("SECRET=needle value\n", encoding="utf-8")
    (project / "state.sqlite3").write_text("needle value\n", encoding="utf-8")
    (project / "node_modules" / "package" / "index.js").write_text(
        "needle value\n", encoding="utf-8")
    (project / ".jarvis" / "history.json").write_text(
        "needle value\n", encoding="utf-8")

    results = _search_project_files(str(project), "needle")
    assert [(row["relative"], row["line"]) for row in results] == [
        ("src/app.py", 2)]
    assert _search_project_files(str(project), "n") == []


def test_symbol_navigation_detects_python_and_typescript_declarations():
    from gui.developer_dashboard import _symbols_in_source

    python_symbols = _symbols_in_source(
        "class Worker:\n    def run(self):\n        return 1\n", ".py")
    assert [(item["name"], item["line"]) for item in python_symbols] == [
        ("Worker", 1), ("run", 2)]
    ts_symbols = _symbols_in_source(
        "export function start() {}\nclass Panel {}\nconst state = {};\n", ".ts")
    assert [(item["name"], item["line"]) for item in ts_symbols] == [
        ("start", 1), ("Panel", 2), ("state", 3)]


def test_git_status_hides_staged_secret_paths_and_parses_visible_files(tmp_path):
    import shutil
    import subprocess

    import pytest
    from gui.developer_dashboard import _git_status

    if not shutil.which("git"):
        pytest.skip("Git is unavailable")
    project = tmp_path / "repo"
    project.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=project, check=True)
    (project / "source file.py").write_text("print('ok')\n", encoding="utf-8")
    (project / ".env").write_text("TOKEN=private\n", encoding="utf-8")
    subprocess.run(["git", "add", "--", "source file.py", ".env"],
                   cwd=project, check=True)

    status = _git_status(str(project))
    assert [change["path"] for change in status["changes"]] == ["source file.py"]
    assert status["changes"][0]["staged"] is True
    assert status["sensitive_staged"] is True
