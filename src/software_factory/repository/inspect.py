"""Read-only snapshot of a target repository."""

from __future__ import annotations

from pathlib import Path

from software_factory.repository.discover import language_markers, suggest_test_commands
from software_factory.util import clip

_SKIP = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
}


def inspect_repository(root: Path, *, file_limit: int = 300) -> dict:
    root = Path(root)
    files: list[str] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        if any(part in _SKIP for part in relative.parts):
            continue
        files.append(relative.as_posix())
        if len(files) >= file_limit:
            break
    files.sort()
    instructions = _read_instructions(root)
    return {
        "file_tree": files,
        "file_count_listed": len(files),
        "markers": language_markers(root),
        "likely_test_commands": [command.display for command in suggest_test_commands(root)],
        "readme_excerpt": _read_readme(root),
        "project_instructions": instructions,
    }


def _read_instructions(root: Path) -> str:
    for name in ("AGENTS.md", "agents.md"):
        path = root / name
        if path.is_file():
            try:
                return clip(path.read_text(encoding="utf-8"), 12_000)
            except OSError:
                return ""
    return ""


def _read_readme(root: Path) -> str:
    for name in ("README.md", "README.rst", "README.txt", "README"):
        path = root / name
        if path.is_file():
            try:
                return clip(path.read_text(encoding="utf-8", errors="ignore"), 4_000)
            except OSError:
                return ""
    return ""
