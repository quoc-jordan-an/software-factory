from pathlib import Path

import pytest

from software_factory.exceptions import ToolError
from software_factory.logging_utils import redact, sanitize
from software_factory.security.sandbox import (
    assert_shell_command_safe,
    is_deploy_command,
    resolve_in_workspace,
    scrub_env,
)


def test_path_traversal_and_symlink_escape(tmp_path: Path):
    workspace = tmp_path / "repo"
    workspace.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("secret", encoding="utf-8")
    (workspace / "link.txt").symlink_to(outside)
    with pytest.raises(ToolError):
        resolve_in_workspace(workspace, "../secret.txt")
    with pytest.raises(ToolError):
        resolve_in_workspace(workspace, "/etc/passwd")
    with pytest.raises(ToolError):
        resolve_in_workspace(workspace, "link.txt")
    with pytest.raises(ToolError):
        resolve_in_workspace(workspace, ".git/config")


def test_shell_blocks_git_writes_parent_dirs_and_deploys():
    assert_shell_command_safe("python -m pytest")
    assert_shell_command_safe("git status --short")
    with pytest.raises(ToolError):
        assert_shell_command_safe("git push --force origin main")
    with pytest.raises(ToolError):
        assert_shell_command_safe("git commit -m 'nope'")
    with pytest.raises(ToolError):
        assert_shell_command_safe("cat ../.env")
    with pytest.raises(ToolError):
        assert_shell_command_safe("npm publish")
    assert is_deploy_command("npm publish")


def test_environment_scrub_removes_secrets_unless_explicitly_allowed():
    env = scrub_env(
        {"PATH": "/usr/bin", "OPENAI_API_KEY": "sk-secret", "GH_TOKEN": "abc", "HOME": "/home/dev"},
        allow={"GH_TOKEN"},
    )
    assert "OPENAI_API_KEY" not in env
    assert env["GH_TOKEN"] == "abc"
    assert env["PATH"] == "/usr/bin"


def test_git_config_keys_survive_the_secret_scrub():
    env = scrub_env(
        {
            "PATH": "/usr/bin",
            "OPENAI_API_KEY": "sk-secret",
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "user.email",
            "GIT_CONFIG_VALUE_0": "dev@example.com",
        }
    )
    assert env["GIT_CONFIG_COUNT"] == "1"
    assert env["GIT_CONFIG_KEY_0"] == "user.email"
    assert env["GIT_CONFIG_VALUE_0"] == "dev@example.com"
    assert "OPENAI_API_KEY" not in env


def test_redaction_removes_keys_from_logs():
    text = "failed for sk-test-secret and https://user:password@github.com/acme/repo.git"
    cleaned = redact(text)
    assert "sk-test-secret" not in cleaned
    assert "password" not in cleaned
    event = sanitize({"api_key": "sk-test-secret", "event": "provider", "detail": text})
    assert event["api_key"] == "[redacted]"
    assert "sk-test-secret" not in event["detail"]
