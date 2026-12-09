"""Discover how a repository expects to be tested.

The factory does not assume a language. It looks for the markers a repository
already committed and returns the commands those markers imply.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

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
_PYTHON_MARKERS = ("pyproject.toml", "requirements.txt", "setup.py", "setup.cfg", "pytest.ini", "tox.ini")
_SOURCE_SUFFIXES = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".go": "go",
    ".java": "java",
    ".rs": "rust",
}


@dataclass(frozen=True)
class TestCommand:
    display: str
    argv: list[str]
    language: str


def suggest_test_commands(root: Path) -> list[TestCommand]:
    root = Path(root)
    counts = _extension_counts(root)
    commands: list[TestCommand] = []
    if _looks_python(root, counts):
        commands.append(TestCommand("python -m pytest", _pytest_argv(root), "python"))
    if (root / "package.json").is_file() and _package_has_test_script(root / "package.json"):
        language = "typescript" if counts.get("typescript", 0) >= counts.get("javascript", 0) else "javascript"
        commands.append(TestCommand("npm test", ["npm", "test"], language))
    if (root / "go.mod").is_file():
        commands.append(TestCommand("go test ./...", ["go", "test", "./..."], "go"))
    if (root / "pom.xml").is_file():
        commands.append(TestCommand("mvn -q test", ["mvn", "-q", "test"], "java"))
    if (root / "build.gradle").is_file() or (root / "build.gradle.kts").is_file():
        if (root / "gradlew").is_file():
            commands.append(TestCommand("./gradlew test", ["./gradlew", "test"], "java"))
        else:
            commands.append(TestCommand("gradle test", ["gradle", "test"], "java"))
    if (root / "Cargo.toml").is_file():
        commands.append(TestCommand("cargo test", ["cargo", "test"], "rust"))
    makefile = root / "Makefile"
    if makefile.is_file() and _has_make_target(makefile, "test"):
        commands.append(TestCommand("make test", ["make", "test"], "make"))
    return _dedupe(commands)


def choose_primary(commands: list[TestCommand], root: Path) -> TestCommand | None:
    if not commands:
        return None
    counts = _extension_counts(root)
    if not counts:
        return commands[0]
    dominant = max(counts, key=lambda name: counts[name])
    for command in commands:
        if command.language == dominant:
            return command
    return commands[0]


def language_markers(root: Path) -> dict[str, bool]:
    counts = _extension_counts(root)
    root = Path(root)
    return {
        "python": _looks_python(root, counts),
        "javascript": counts.get("javascript", 0) > 0 or (root / "package.json").is_file(),
        "typescript": counts.get("typescript", 0) > 0,
        "go": (root / "go.mod").is_file() or counts.get("go", 0) > 0,
        "java": (root / "pom.xml").is_file()
        or (root / "build.gradle").is_file()
        or counts.get("java", 0) > 0,
        "rust": (root / "Cargo.toml").is_file() or counts.get("rust", 0) > 0,
        "make": (root / "Makefile").is_file(),
    }


def _looks_python(root: Path, counts: dict[str, int]) -> bool:
    if counts.get("python", 0) > 0:
        return True
    return any((root / name).is_file() for name in _PYTHON_MARKERS)


def _extension_counts(root: Path) -> dict[str, int]:
    counts: dict[str, int] = {}
    for path in _files(root):
        language = _SOURCE_SUFFIXES.get(path.suffix.lower())
        if language:
            counts[language] = counts.get(language, 0) + 1
    return counts


def _files(root: Path):
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if any(part in _SKIP for part in path.relative_to(root).parts):
            continue
        yield path


def _package_has_test_script(path: Path) -> bool:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    scripts = data.get("scripts") if isinstance(data, dict) else None
    return isinstance(scripts, dict) and "test" in scripts


def _has_make_target(path: Path, target: str) -> bool:
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")[:65_536]
    except OSError:
        return False
    return re.search(rf"^{re.escape(target)}\s*:", text, re.M) is not None


def _pytest_argv(root: Path) -> list[str]:
    """Run pytest inside the target project, not a parent repository.

    Task workspaces live under the factory checkout. Without an explicit
    config file, pytest would walk upward and collect the factory's own tests.
    """

    argv = [sys.executable, "-m", "pytest", "--rootdir", "."]
    for name in ("pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini"):
        if (root / name).is_file():
            return [*argv, "-c", name]
    return [*argv, "-c", "/dev/null"]


def _dedupe(commands: list[TestCommand]) -> list[TestCommand]:
    seen: set[str] = set()
    unique: list[TestCommand] = []
    for command in commands:
        if command.display in seen:
            continue
        seen.add(command.display)
        unique.append(command)
    return unique
