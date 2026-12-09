from pathlib import Path

import pytest

from software_factory.config.schema import AutonomyConfig, PermissionsConfig, RequirementsConfig
from software_factory.exceptions import PermissionDenied, ToolError
from software_factory.security.permissions import PermissionManager
from software_factory.tools.filesystem import FilesystemTools
from software_factory.tools.registry import build_agent_tools
from software_factory.tools.terminal import TerminalTools


def gate(**permissions) -> PermissionManager:
    return PermissionManager(
        AutonomyConfig(
            level="supervised",
            permissions=PermissionsConfig(**permissions),
            requirements=RequirementsConfig(),
        )
    )


def test_filesystem_tools_stay_inside_the_workspace(tmp_path: Path):
    workspace = tmp_path / "repo"
    workspace.mkdir()
    tools = FilesystemTools(workspace, gate())
    written = tools.write_file({"path": "src/app.py", "content": "VALUE = 1\n"})
    assert written.ok
    assert (workspace / "src" / "app.py").read_text(encoding="utf-8") == "VALUE = 1\n"
    replaced = tools.replace_in_file({"path": "src/app.py", "old": "VALUE = 1", "new": "VALUE = 2"})
    assert replaced.ok
    found = tools.search_files({"query": "VALUE"})
    assert "src/app.py" in found.output
    with pytest.raises(ToolError):
        tools.read_file({"path": "../outside.txt"})
    with pytest.raises(ToolError, match="approval"):
        tools.delete_file({"path": "src/app.py"})
    approved = FilesystemTools(
        workspace,
        gate(),
        approvals=[{"kind": "delete_file", "decision": "approved", "path": "src/app.py"}],
    )
    assert approved.delete_file({"path": "src/app.py"}).ok
    assert not (workspace / "src" / "app.py").exists()


def test_modify_permission_blocks_writes(tmp_path: Path):
    workspace = tmp_path / "repo"
    workspace.mkdir()
    tools = FilesystemTools(workspace, gate(modify_files=False))
    with pytest.raises(PermissionDenied):
        tools.write_file({"path": "app.py", "content": "x"})
    registry = build_agent_tools("developer", workspace, gate(modify_files=False), None, command_timeout=5)
    result = registry.execute("write_file", {"path": "app.py", "content": "x"})
    assert result.ok is False
    assert not (workspace / "app.py").exists()


def test_terminal_runs_in_the_workspace_and_blocks_push(tmp_path: Path):
    workspace = tmp_path / "repo"
    workspace.mkdir()
    (workspace / "note.txt").write_text("hello\n", encoding="utf-8")
    terminal = TerminalTools(workspace, gate(), timeout=10)
    result = terminal.run_command({"command": "python -c 'print(123)'"})
    assert result.exit_code == 0
    assert "123" in result.output
    with pytest.raises(ToolError):
        terminal.run_command({"command": "git push --force"})
    with pytest.raises(ToolError):
        terminal.run_command({"command": "npm publish"})
    with pytest.raises(ToolError):
        terminal.run_argv(["/bin/echo", "nope"])


def test_planner_registry_cannot_write(tmp_path: Path):
    registry = build_agent_tools("planner", tmp_path, gate(), None, command_timeout=5)
    assert "write_file" not in registry.names()
    assert "read_file" in registry.names()
    result = registry.execute("write_file", {"path": "a.txt", "content": "x"})
    assert result.ok is False
