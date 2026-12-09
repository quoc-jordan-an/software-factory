"""Read-only git tools exposed to agents.

Commit, push, and merge are intentionally absent. The workflow calls those
operations after permission checks so an agent cannot reach them by asking.
"""

from __future__ import annotations

from pathlib import Path

from software_factory.repository.git import GitWorkspace
from software_factory.tools.base import ToolRegistry, ToolResult, ToolSpec
from software_factory.util import clip


class GitAgentTools:
    def __init__(self, workspace: Path, protected_branches: list[str] | None = None) -> None:
        self.git = GitWorkspace(workspace, protected_branches)

    def register(self, registry: ToolRegistry) -> None:
        registry.register(
            ToolSpec(
                name="git_status",
                description="Show git status for the task workspace.",
                parameters={"type": "object", "properties": {}, "required": []},
            ),
            self.git_status,
        )
        registry.register(
            ToolSpec(
                name="git_diff",
                description="Show the unstaged and untracked diff against HEAD.",
                parameters={"type": "object", "properties": {}, "required": []},
            ),
            self.git_diff,
        )

    def git_status(self, arguments: dict) -> ToolResult:
        del arguments
        output = self.git.status() or "(clean)"
        return ToolResult(name="git_status", ok=True, output=output)

    def git_diff(self, arguments: dict) -> ToolResult:
        del arguments
        parts = [self.git.diff_head()]
        for relative in self.git.untracked()[:20]:
            path = self.git.path / relative
            if path.is_file() and path.stat().st_size <= 100_000:
                try:
                    content = path.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    content = "(unreadable)"
                parts.append(f"--- untracked {relative}\n{content}")
        return ToolResult(name="git_diff", ok=True, output=clip("\n".join(parts), 16_000) or "(no diff)")
