"""Shared fixtures for factory tests."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from software_factory.config.loader import load_settings
from software_factory.config.schema import Settings


def git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True)


def init_repo(path: Path, *, branch: str = "main") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-b", branch)
    git(path, "config", "user.email", "dev@example.com")
    git(path, "config", "user.name", "Dev")
    (path / "README.md").write_text("example project\n", encoding="utf-8")
    git(path, "add", "README.md")
    git(path, "commit", "-m", "initial")
    return path


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    loaded = load_settings()
    return loaded.model_copy(update={"workspace_root": (tmp_path / "workspaces").resolve()})
