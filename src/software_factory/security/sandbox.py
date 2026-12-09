"""Workspace and command boundaries enforced by tools."""

from __future__ import annotations

import os
import re
from pathlib import Path

from software_factory.exceptions import ToolError

_SECRET_ENV = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL|PASSWD)", re.I)
_DEPLOY_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bkubectl\b", re.I), "kubectl"),
    (re.compile(r"\bterraform\s+apply\b", re.I), "terraform apply"),
    (re.compile(r"\bnpm\s+publish\b", re.I), "npm publish"),
    (re.compile(r"\btwine\s+upload\b", re.I), "twine upload"),
    (re.compile(r"\bdocker\s+push\b", re.I), "docker push"),
    (re.compile(r"\bserverless\s+deploy\b", re.I), "serverless deploy"),
    (re.compile(r"\bgcloud\b.+\bdeploy\b", re.I), "gcloud deploy"),
    (re.compile(r"\bflyctl?\s+deploy\b", re.I), "fly deploy"),
]
_DANGEROUS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bsudo\b", re.I), "sudo is not allowed"),
    (re.compile(r"\bmkfs(\.\w+)?\b", re.I), "mkfs is not allowed"),
    (re.compile(r"\bdd\b.+\bif=", re.I), "dd is not allowed"),
    (re.compile(r"\b(shutdown|reboot|poweroff)\b", re.I), "power commands are not allowed"),
    (re.compile(r":\(\)\s*\{"), "refusing this command"),
    (re.compile(r"\b(curl|wget)\b.+\|\s*(sh|bash|zsh)\b", re.I), "piping a download into a shell is not allowed"),
    (re.compile(r"\brm\b.+\s-[a-zA-Z]*r[a-zA-Z]*f?\s+/", re.I), "refusing to delete a filesystem root"),
    (re.compile(r">\s*/dev/sd", re.I), "refusing a raw device write"),
    (re.compile(r"\bchmod\b.+\s777\s+/", re.I), "refusing chmod on a filesystem root"),
]
_READONLY_GIT = re.compile(
    r"\s*git(?:\s+-c\s+\S+)*\s+(status|diff|log|show|rev-parse|ls-files)(?:\s+\S+)*\s*",
    re.I,
)


def is_inside(child: Path, parent: Path) -> bool:
    child_resolved = child.resolve()
    parent_resolved = parent.resolve()
    return child_resolved == parent_resolved or parent_resolved in child_resolved.parents


def resolve_in_workspace(workspace: Path, relative: str) -> Path:
    if relative is None or not str(relative).strip():
        raise ToolError("path is required")
    text = str(relative)
    if "\x00" in text:
        raise ToolError("path contains a null byte")
    raw = Path(text)
    if raw.is_absolute():
        raise ToolError("absolute paths are not allowed")
    if any(part == ".." for part in raw.parts):
        raise ToolError("paths may not contain '..'")
    candidate = (workspace / raw).resolve()
    if not is_inside(candidate, workspace):
        raise ToolError("path escapes the workspace")
    relative_parts = candidate.relative_to(workspace.resolve()).parts
    if relative_parts and relative_parts[0] == ".git":
        raise ToolError("refusing to access .git")
    return candidate


def scrub_env(source: dict[str, str] | None = None, *, allow: set[str] | None = None) -> dict[str, str]:
    """Copy an environment without credentials.

    ``allow`` is for workflow actions that must see a specific variable, such
    as ``GH_TOKEN`` when creating a pull request. Agent shells pass no extras.
    """

    allow = allow or set()
    cleaned: dict[str, str] = {}
    for key, value in (source or os.environ).items():
        if key in allow:
            cleaned[key] = value
            continue
        # Git's GIT_CONFIG_KEY_* names look like secrets. gh invokes git, and git
        # requires the matching KEY and VALUE whenever GIT_CONFIG_COUNT is set.
        if key.startswith("GIT_CONFIG_"):
            cleaned[key] = value
            continue
        if _SECRET_ENV.search(key):
            continue
        if key in {"SSH_AUTH_SOCK", "SSH_AGENT_PID"} and key not in allow:
            continue
        cleaned[key] = value
    cleaned["PYTHONUNBUFFERED"] = "1"
    cleaned["PYTHONDONTWRITEBYTECODE"] = "1"
    return cleaned


def assert_shell_command_safe(command: str) -> None:
    if not command or not command.strip():
        raise ToolError("command is required")
    if is_deploy_command(command):
        raise ToolError("deployment commands are not allowed in the agent shell")
    if len(command) > 4000:
        raise ToolError("command is too long")
    if "\x00" in command:
        raise ToolError("command contains a null byte")
    for pattern, message in _DANGEROUS:
        if pattern.search(command):
            raise ToolError(message)
    if re.search(r"\bgit\b", command, re.I) and not _READONLY_GIT.fullmatch(command):
        raise ToolError(
            "the agent shell may only run read-only git commands "
            "(status, diff, log, show, rev-parse, ls-files)"
        )
    for token in _tokens(command):
        if any(part == ".." for part in re.split(r"[\\/]", token)):
            raise ToolError("commands may not reference '..'")
        if token.startswith("/") and token != "/dev/null":
            raise ToolError(f"absolute paths are not allowed in commands: {token}")


def is_deploy_command(command: str) -> bool:
    return any(pattern.search(command) for pattern, _name in _DEPLOY_PATTERNS)


def assert_argv_safe(argv: list[str], interpreter: str, workspace: Path | None = None) -> None:
    if not argv:
        raise ToolError("command is required")
    executable = argv[0]
    if executable != interpreter:
        if executable.startswith("-"):
            raise ToolError("refusing to run an executable by path")
        if "/" in executable or executable.startswith(".") or "\\" in executable:
            if workspace is None:
                raise ToolError("refusing to run an executable by path")
            resolved = resolve_in_workspace(workspace, executable)
            if not resolved.is_file():
                raise ToolError("executable is not in the workspace")
        elif any(part == ".." for part in re.split(r"[\\/]", executable)):
            raise ToolError("refusing to run an executable by path")
    for argument in argv[1:]:
        if any(part == ".." for part in re.split(r"[\\/]", argument)):
            raise ToolError("command arguments may not reference '..'")
        if argument.startswith("/") and argument != "/dev/null":
            raise ToolError("absolute paths are not allowed in command arguments")


def _tokens(command: str) -> list[str]:
    return [token.strip("\"'") for token in re.findall(r"[^\s\"']+|\"[^\"]*\"|'[^']*'", command)]
