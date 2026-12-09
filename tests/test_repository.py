import subprocess
from pathlib import Path

import pytest

from software_factory.exceptions import PermissionDenied, WorkspaceError
from software_factory.repository.discover import choose_primary, suggest_test_commands
from software_factory.repository.git import GitWorkspace, github_ssh_url
from software_factory.repository.manager import RepositoryManager, checkout_key
from tests.conftest import git, init_repo


def test_clone_preserves_uncommitted_source_changes(tmp_path: Path):
    source = init_repo(tmp_path / "source")
    (source / "dirty.txt").write_text("do not lose me\n", encoding="utf-8")
    before = subprocess.run(["git", "status", "--porcelain"], cwd=source, capture_output=True, text=True)
    manager = RepositoryManager(tmp_path / "workspaces", protected_branches=["main"], branch_prefix="factory")
    prepared = manager.create("task-preserve", str(source))
    after = subprocess.run(["git", "status", "--porcelain"], cwd=source, capture_output=True, text=True)
    assert before.stdout == after.stdout
    assert "dirty.txt" in before.stdout
    assert not (prepared.repo_path / "dirty.txt").exists()
    assert (prepared.repo_path / "README.md").exists()
    workspace = GitWorkspace(prepared.repo_path)
    assert workspace.current_branch() == "factory/task-preserve"
    assert workspace.current_branch() != "main"
    branches = git(source, "branch", "--list")
    assert "factory/task-preserve" not in branches.stdout


def test_cleanup_refuses_directories_the_factory_did_not_create(tmp_path: Path):
    source = init_repo(tmp_path / "source")
    manager = RepositoryManager(tmp_path / "workspaces", protected_branches=["main"], branch_prefix="factory")
    prepared = manager.create("task-clean", str(source))
    unrelated = tmp_path / "unrelated"
    unrelated.mkdir()
    with pytest.raises(WorkspaceError):
        manager.cleanup("unrelated")
    assert unrelated.exists()
    assert source.exists()
    manager.cleanup("task-clean")
    assert not prepared.task_dir.exists()
    assert source.exists()


def _mark_finished(workspaces: Path, task_id: str) -> None:
    directory = workspaces / task_id
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "state.json").write_text(
        '{"task_id": "' + task_id + '", "status": "completed"}',
        encoding="utf-8",
    )


def test_a_later_task_reuses_the_checkout_and_updates_the_default_branch(tmp_path: Path):
    source = init_repo(tmp_path / "source")
    workspaces = tmp_path / "workspaces"
    manager = RepositoryManager(workspaces, protected_branches=["main"], branch_prefix="factory")
    first = manager.create("task-first", str(source))
    _mark_finished(workspaces, "task-first")
    (source / "later.txt").write_text("from main\n", encoding="utf-8")
    git(source, "add", "later.txt")
    git(source, "commit", "-m", "later")
    second = manager.create("task-second", str(source))
    assert second.repo_path == first.repo_path
    assert second.reused is True
    assert second.branch == "factory/task-second"
    assert (second.repo_path / "later.txt").read_text(encoding="utf-8") == "from main\n"
    assert len(list((workspaces / "checkouts").glob("*/*"))) >= 1
    assert len([path for path in (workspaces / "checkouts").iterdir() if path.is_dir() and not path.name.startswith(".")]) == 1


def test_a_busy_checkout_gets_a_second_clone(tmp_path: Path):
    source = init_repo(tmp_path / "source")
    manager = RepositoryManager(tmp_path / "workspaces", protected_branches=["main"], branch_prefix="factory")
    first = manager.create("task-busy", str(source))
    second = manager.create("task-parallel", str(source))
    assert second.repo_path != first.repo_path
    assert second.reused is False
    assert (second.repo_path / "README.md").exists()
    assert (first.repo_path / "README.md").exists()


def test_github_https_origin_is_rewritten_to_ssh(tmp_path: Path):
    repo = init_repo(tmp_path / "repo")
    git(repo, "remote", "add", "origin", "https://github.com/quoc-jordan-an/test-repo-for-factory.git")
    workspace = GitWorkspace(repo)
    assert workspace.use_github_ssh_origin() == "git@github.com:quoc-jordan-an/test-repo-for-factory.git"
    assert github_ssh_url("ssh://git@github.com/acme/widget.git") == "git@github.com:acme/widget.git"
    assert checkout_key("https://github.com/acme/widget.git") == checkout_key("git@github.com:acme/widget.git")


def test_existing_workspace_is_not_overwritten(tmp_path: Path):
    source = init_repo(tmp_path / "source")
    manager = RepositoryManager(tmp_path / "workspaces", protected_branches=["main"], branch_prefix="factory")
    manager.create("task-once", str(source))
    with pytest.raises(WorkspaceError):
        manager.create("task-once", str(source))


def test_commit_and_push_never_touch_protected_branches_or_force(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    repo = init_repo(tmp_path / "repo")
    git_repo = GitWorkspace(repo, ["main"])
    (repo / "README.md").write_text("changed\n", encoding="utf-8")
    with pytest.raises(PermissionDenied):
        git_repo.commit_all("should not land on main")
    assert git(repo, "rev-parse", "HEAD").stdout == git(repo, "rev-parse", "main").stdout
    git_repo.checkout_new("factory/task-push")
    sha = git_repo.commit_all("factory: add a note\n")
    assert sha
    assert git_repo.current_branch() == "factory/task-push"
    commands: list[list[str]] = []

    def fake_run(args, **kwargs):
        commands.append(list(args))

        class Completed:
            returncode = 0
            stdout = "factory/task-push\n" if "rev-parse" in args else ""
            stderr = ""

        return Completed()

    monkeypatch.setattr(subprocess, "run", fake_run)
    git_repo.push("origin", "factory/task-push")
    push_commands = [command for command in commands if "push" in command]
    assert len(push_commands) == 1
    assert "--force" not in push_commands[0]
    assert "-f" not in push_commands[0]
    assert "factory/task-push:factory/task-push" in push_commands[0]
    with pytest.raises(PermissionDenied):
        git_repo.push("origin", "main")


def test_discovery_is_driven_by_repository_markers(tmp_path: Path):
    python_repo = tmp_path / "py"
    python_repo.mkdir()
    (python_repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    (python_repo / "tests").mkdir()
    commands = suggest_test_commands(python_repo)
    primary = choose_primary(commands, python_repo)
    assert primary is not None
    assert primary.display == "python -m pytest"
    assert "/dev/null" in primary.argv

    node_repo = tmp_path / "js"
    node_repo.mkdir()
    (node_repo / "package.json").write_text('{"scripts": {"test": "node --test"}}', encoding="utf-8")
    (node_repo / "index.js").write_text("module.exports = 1;\n", encoding="utf-8")
    node_commands = suggest_test_commands(node_repo)
    assert any(command.display == "npm test" for command in node_commands)

    go_repo = tmp_path / "go"
    go_repo.mkdir()
    (go_repo / "go.mod").write_text("module example.com/demo\n\ngo 1.22\n", encoding="utf-8")
    assert any(command.display == "go test ./..." for command in suggest_test_commands(go_repo))
