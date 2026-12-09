"""Command execution bounded to the task workspace."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from pathlib import Path

from software_factory.exceptions import ToolError
from software_factory.logging_utils import TaskLogger
from software_factory.security.permissions import PermissionManager
from software_factory.security.sandbox import (
    assert_argv_safe,
    assert_shell_command_safe,
    is_deploy_command,
    resolve_in_workspace,
    scrub_env,
)
from software_factory.tools.base import ToolRegistry, ToolResult, ToolSpec
from software_factory.util import clip


class TerminalTools:
    def __init__(
        self,
        workspace: Path,
        permissions: PermissionManager,
        logger: TaskLogger | None = None,
        timeout: float = 120,
        approvals: list[dict] | None = None,
    ) -> None:
        self.workspace = Path(workspace)
        self.permissions = permissions
        self.logger = logger
        self.timeout = timeout
        self.approvals = approvals or []

    def register(self, registry: ToolRegistry) -> None:
        registry.register(
            ToolSpec(
                name="run_command",
                description=(
                    "Run a command with its working directory inside the workspace. "
                    "Commit, push, merge, force push, and deployment commands are rejected."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "command": {"type": "string", "description": "Shell command to run."},
                        "cwd": {
                            "type": "string",
                            "description": "Workspace-relative working directory. Defaults to the repository root.",
                        },
                    },
                    "required": ["command"],
                },
            ),
            self.run_command,
        )

    def run_command(self, arguments: dict) -> ToolResult:
        self.permissions.require("run_commands")
        command = arguments.get("command")
        if not isinstance(command, str):
            raise ToolError("command is required")
        self._reject_deploy(command)
        assert_shell_command_safe(command)
        cwd = resolve_in_workspace(self.workspace, arguments.get("cwd") or ".")
        if not cwd.is_dir():
            raise ToolError("working directory does not exist")
        return self._spawn(command, cwd=cwd, shell=True, display=command, name="run_command")

    def run_argv(self, argv: list[str], *, permission: str = "run_tests") -> ToolResult:
        """Run a structured command built by the factory, not by the agent."""

        self.permissions.require(permission)
        assert_argv_safe(argv, sys.executable, self.workspace)
        display = " ".join(argv)
        return self._spawn(argv, cwd=self.workspace, shell=False, display=display, name="run_command")

    def _reject_deploy(self, command: str) -> None:
        if not is_deploy_command(command):
            return
        approved = any(
            item.get("kind") == "deploy" and item.get("decision") == "approved" for item in self.approvals
        )
        decision = self.permissions.evaluate_deploy(human_approved=True if approved else None)
        if not decision.allowed:
            raise ToolError(decision.reason)

    def _spawn(
        self,
        command: str | list[str],
        *,
        cwd: Path,
        shell: bool,
        display: str,
        name: str,
    ) -> ToolResult:
        process = subprocess.Popen(
            command,
            cwd=cwd,
            env=scrub_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            shell=shell,
            start_new_session=True,
        )
        timed_out = False
        try:
            stdout, stderr = process.communicate(timeout=self.timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            os.killpg(process.pid, signal.SIGKILL)
            stdout, stderr = process.communicate()
        output = stdout or ""
        if stderr:
            output = f"{output}\n{stderr}" if output else stderr
        exit_code = 124 if timed_out else process.returncode
        error = "command timed out" if timed_out else None
        if self.logger is not None:
            self.logger.event(
                event="command",
                command=display,
                exit_code=exit_code,
                timed_out=timed_out,
            )
        return ToolResult(
            name=name,
            ok=exit_code == 0,
            output=clip(output, 16_000),
            error=error,
            exit_code=exit_code,
        )
