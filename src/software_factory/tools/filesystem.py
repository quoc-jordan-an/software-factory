"""Filesystem tools bounded to one workspace."""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path

from software_factory.exceptions import ToolError
from software_factory.logging_utils import TaskLogger
from software_factory.security.permissions import PermissionManager
from software_factory.security.sandbox import is_inside, resolve_in_workspace
from software_factory.tools.base import ToolRegistry, ToolResult, ToolSpec
from software_factory.util import clip

_SKIP = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build"}
_MAX_READ_BYTES = 200_000


class FilesystemTools:
    def __init__(
        self,
        workspace: Path,
        permissions: PermissionManager,
        logger: TaskLogger | None = None,
        approvals: list[dict] | None = None,
    ) -> None:
        self.workspace = Path(workspace)
        self.permissions = permissions
        self.logger = logger
        self.approvals = approvals or []

    def register_read(self, registry: ToolRegistry) -> None:
        registry.register(
            ToolSpec(
                name="list_dir",
                description="List one directory inside the workspace. Paths are workspace-relative.",
                parameters=_object({"path": _string("Workspace-relative directory. Defaults to the root.")}, []),
            ),
            self.list_dir,
        )
        registry.register(
            ToolSpec(
                name="read_file",
                description="Read a UTF-8 text file inside the workspace. Line numbers are 1-based.",
                parameters=_object(
                    {
                        "path": _string("Workspace-relative file path."),
                        "start_line": _integer("First line to return. Defaults to 1."),
                        "end_line": _integer("Last line to return. Defaults to a short window."),
                    },
                    ["path"],
                ),
            ),
            self.read_file,
        )
        registry.register(
            ToolSpec(
                name="search_files",
                description="Search file contents inside the workspace. The query is literal unless regex is true.",
                parameters=_object(
                    {
                        "query": _string("Text or regular expression to find."),
                        "glob": _string("Optional fnmatch glob, for example *.py."),
                        "regex": {"type": "boolean", "description": "Interpret query as a regular expression."},
                    },
                    ["query"],
                ),
            ),
            self.search_files,
        )

    def register_write(self, registry: ToolRegistry) -> None:
        registry.register(
            ToolSpec(
                name="write_file",
                description="Create or replace a UTF-8 file inside the workspace.",
                parameters=_object(
                    {
                        "path": _string("Workspace-relative file path."),
                        "content": _string("Full new file contents."),
                    },
                    ["path", "content"],
                ),
            ),
            self.write_file,
        )
        registry.register(
            ToolSpec(
                name="replace_in_file",
                description="Replace one exact occurrence of old text in a workspace file.",
                parameters=_object(
                    {
                        "path": _string("Workspace-relative file path."),
                        "old": _string("Exact text to replace. It must match once."),
                        "new": _string("Replacement text."),
                    },
                    ["path", "old", "new"],
                ),
            ),
            self.replace_in_file,
        )
        registry.register(
            ToolSpec(
                name="delete_file",
                description="Delete one file. This requires a prior explicit human approval for that path.",
                parameters=_object({"path": _string("Workspace-relative file path.")}, ["path"]),
            ),
            self.delete_file,
        )

    def list_dir(self, arguments: dict) -> ToolResult:
        self.permissions.require("read_files")
        path = resolve_in_workspace(self.workspace, arguments.get("path") or ".")
        if not path.exists():
            raise ToolError("directory does not exist")
        if not path.is_dir():
            raise ToolError("path is not a directory")
        entries = []
        for child in sorted(path.iterdir(), key=lambda item: item.name)[:200]:
            kind = "dir" if child.is_dir() else "file"
            entries.append(f"{kind} {child.name}")
        return ToolResult(name="list_dir", ok=True, output="\n".join(entries))

    def read_file(self, arguments: dict) -> ToolResult:
        self.permissions.require("read_files")
        path = resolve_in_workspace(self.workspace, _required(arguments, "path"))
        if not path.is_file():
            raise ToolError("file does not exist")
        if path.stat().st_size > _MAX_READ_BYTES:
            raise ToolError("file is too large to read")
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError as exc:
            raise ToolError("file is not UTF-8 text") from exc
        start = int(arguments.get("start_line") or 1)
        end = int(arguments.get("end_line") or (start + 399))
        if start < 1:
            start = 1
        selected = lines[start - 1 : end]
        numbered = [f"{index}|{line}" for index, line in enumerate(selected, start=start)]
        header = f"{path.relative_to(self.workspace.resolve())} lines {start}-{start + len(selected) - 1}"
        return ToolResult(name="read_file", ok=True, output=clip(header + "\n" + "\n".join(numbered), 16_000))

    def search_files(self, arguments: dict) -> ToolResult:
        self.permissions.require("read_files")
        query = _required(arguments, "query")
        pattern = re.compile(query if arguments.get("regex") else re.escape(query))
        glob = arguments.get("glob")
        matches: list[str] = []
        for path in self.workspace.rglob("*"):
            if not path.is_file():
                continue
            if any(part in _SKIP for part in path.relative_to(self.workspace).parts):
                continue
            if not is_inside(path, self.workspace):
                continue
            relative = path.relative_to(self.workspace.resolve()).as_posix()
            if glob and not fnmatch.fnmatch(relative, glob) and not fnmatch.fnmatch(path.name, glob):
                continue
            if path.stat().st_size > _MAX_READ_BYTES:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            for number, line in enumerate(text.splitlines(), start=1):
                if pattern.search(line):
                    matches.append(f"{relative}:{number}:{line[:200]}")
                    if len(matches) >= 40:
                        return ToolResult(name="search_files", ok=True, output="\n".join(matches))
        return ToolResult(name="search_files", ok=True, output="\n".join(matches) or "no matches")

    def write_file(self, arguments: dict) -> ToolResult:
        self.permissions.require("modify_files")
        path = resolve_in_workspace(self.workspace, _required(arguments, "path"))
        content = arguments.get("content")
        if not isinstance(content, str):
            raise ToolError("content must be a string")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        relative = path.relative_to(self.workspace.resolve()).as_posix()
        return ToolResult(name="write_file", ok=True, output=f"wrote {relative} ({len(content)} characters)")

    def replace_in_file(self, arguments: dict) -> ToolResult:
        self.permissions.require("modify_files")
        path = resolve_in_workspace(self.workspace, _required(arguments, "path"))
        if not path.is_file():
            raise ToolError("file does not exist")
        old = arguments.get("old")
        new = arguments.get("new")
        if not isinstance(old, str) or old == "":
            raise ToolError("old text is required")
        if not isinstance(new, str):
            raise ToolError("new text must be a string")
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            raise ToolError("file is not UTF-8 text") from exc
        count = text.count(old)
        if count == 0:
            raise ToolError("old text was not found")
        if count > 1:
            raise ToolError("old text matched more than once; include more surrounding context")
        path.write_text(text.replace(old, new, 1), encoding="utf-8")
        relative = path.relative_to(self.workspace.resolve()).as_posix()
        return ToolResult(name="replace_in_file", ok=True, output=f"updated {relative}")

    def delete_file(self, arguments: dict) -> ToolResult:
        self.permissions.require("modify_files")
        relative = _required(arguments, "path")
        path = resolve_in_workspace(self.workspace, relative)
        approved = any(
            item.get("kind") == "delete_file"
            and item.get("decision") == "approved"
            and item.get("path") == relative
            for item in self.approvals
        )
        if not approved:
            raise ToolError(
                f"deleting {relative} requires explicit human approval. "
                "Edit the file instead, or ask the operator to approve this path."
            )
        if not path.is_file():
            raise ToolError("file does not exist")
        path.unlink()
        return ToolResult(name="delete_file", ok=True, output=f"deleted {relative}")


def _required(arguments: dict, key: str) -> str:
    value = arguments.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ToolError(f"{key} is required")
    return value


def _string(description: str) -> dict:
    return {"type": "string", "description": description}


def _integer(description: str) -> dict:
    return {"type": "integer", "description": description}


def _object(properties: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": properties, "required": required}
