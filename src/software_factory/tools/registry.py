"""Assemble the tool set for one agent role."""

from __future__ import annotations

from pathlib import Path

from software_factory.logging_utils import TaskLogger
from software_factory.security.permissions import PermissionManager
from software_factory.tools.base import ToolRegistry
from software_factory.tools.filesystem import FilesystemTools
from software_factory.tools.git_tools import GitAgentTools
from software_factory.tools.terminal import TerminalTools


def build_agent_tools(
    role: str,
    workspace: Path,
    permissions: PermissionManager,
    logger: TaskLogger | None,
    *,
    command_timeout: float,
    approvals: list[dict] | None = None,
    protected_branches: list[str] | None = None,
) -> ToolRegistry:
    registry = ToolRegistry(logger)
    files = FilesystemTools(workspace, permissions, logger, approvals)
    if role in {"planner", "developer", "tester", "reviewer"}:
        files.register_read(registry)
    if role == "developer":
        files.register_write(registry)
        TerminalTools(workspace, permissions, logger, command_timeout, approvals).register(registry)
    if role == "tester":
        TerminalTools(workspace, permissions, logger, command_timeout, approvals).register(registry)
    if role in {"developer", "tester", "reviewer", "planner"}:
        GitAgentTools(workspace, protected_branches).register(registry)
    return registry
