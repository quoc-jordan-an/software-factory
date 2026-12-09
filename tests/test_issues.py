"""factory issues selects a GitHub repository and leaves it untouched."""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from typer.testing import CliRunner

from software_factory.cli.main import app

runner = CliRunner()
REPO = "https://github.com/quoc-jordan-an/test-repo-for-factory"
SLUG = "quoc-jordan-an/test-repo-for-factory"


@dataclass(frozen=True)
class _Issue:
    number: int
    title: str
    body: str
    labels: tuple[str, ...]


def _issue(number: int, *labels: str, title: str = "Title", body: str = "Body") -> _Issue:
    return _Issue(number, title, body, labels)


class FakeGitHub:
    """Records the GitHub operations a command asks for."""

    def __init__(self, labels: set[str] | None = None, issues: list | None = None) -> None:
        self.labels = set(labels or ())
        self.issues = list(issues or [])
        self.events: list[tuple] = []

    def list_labels(self, repo: str) -> set[str]:
        self.events.append(("labels", repo))
        return set(self.labels)

    def list_issues(self, repo: str) -> list:
        self.events.append(("list", repo))
        return list(self.issues)

    def create_label(self, repo: str, name: str) -> None:
        self.events.append(("create", repo, name))

    def add_label(self, repo: str, number: int, label: str) -> None:
        self.events.append(("add", repo, number, label))

    def remove_label(self, repo: str, number: int, label: str) -> None:
        self.events.append(("remove", repo, number, label))

    def comment(self, repo: str, number: int, body: str) -> None:
        self.events.append(("comment", repo, number, body))

    def close(self, repo: str, number: int) -> None:
        self.events.append(("close", repo, number))


def _install(monkeypatch: pytest.MonkeyPatch, github: FakeGitHub) -> None:
    monkeypatch.setattr("software_factory.cli.main.GhIssueTracker", lambda: github)


def _run(repo: str):
    return runner.invoke(app, ["issues", "--repo", repo])


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/acme/widget",
        "https://github.com/acme/widget.git",
        "ssh://git@github.com/acme/widget.git",
        "git@github.com:acme/widget.git",
    ],
)
def test_https_ssh_and_git_urls_select_the_same_repository(monkeypatch: pytest.MonkeyPatch, url: str):
    github = FakeGitHub()
    _install(monkeypatch, github)
    result = _run(url)
    assert result.exit_code == 0
    assert github.events == [("labels", "acme/widget")]


def test_a_local_path_is_rejected_before_any_issue_is_read(monkeypatch: pytest.MonkeyPatch):
    github = FakeGitHub({"ready-for-agent"}, [_issue(1, "ready-for-agent")])
    _install(monkeypatch, github)
    result = _run("/tmp/local-repo")
    assert result.exit_code == 1
    assert "GitHub URL" in result.stderr
    assert github.events == []


def test_a_non_github_url_is_rejected(monkeypatch: pytest.MonkeyPatch):
    github = FakeGitHub({"ready-for-agent"}, [_issue(1, "ready-for-agent")])
    _install(monkeypatch, github)
    result = _run("https://gitlab.com/acme/widget")
    assert result.exit_code == 1
    assert "GitHub URL" in result.stderr
    assert github.events == []


def test_a_repository_without_ready_for_agent_is_left_untouched(monkeypatch: pytest.MonkeyPatch):
    github = FakeGitHub({"bug"}, [_issue(7, "bug", title="Bug report", body="It fails.")])
    _install(monkeypatch, github)
    result = _run(REPO)
    assert result.exit_code == 0
    assert github.events == [("labels", SLUG)]


def test_an_open_issue_without_ready_for_agent_is_left_alone(monkeypatch: pytest.MonkeyPatch):
    github = FakeGitHub(
        {"ready-for-agent", "needs-info"},
        [_issue(4, "needs-info", title="Draft", body="Not ready.")],
    )
    _install(monkeypatch, github)
    result = _run(REPO)
    assert result.exit_code == 0
    assert github.events == [("labels", SLUG), ("list", SLUG)]


def test_an_issue_labeled_bug_but_not_ready_is_left_alone(monkeypatch: pytest.MonkeyPatch):
    github = FakeGitHub(
        {"ready-for-agent", "bug"},
        [_issue(8, "bug", title="Crash", body="It crashes.")],
    )
    _install(monkeypatch, github)
    result = _run(REPO)
    assert result.exit_code == 0
    assert github.events == [("labels", SLUG), ("list", SLUG)]


def test_an_issue_labeled_factory_running_is_skipped(monkeypatch: pytest.MonkeyPatch):
    github = FakeGitHub(
        {"ready-for-agent", "factory:running"},
        [_issue(9, "ready-for-agent", "factory:running", title="Claimed", body="In progress.")],
    )
    _install(monkeypatch, github)
    result = _run(REPO)
    assert result.exit_code == 0
    assert github.events == [("labels", SLUG), ("list", SLUG)]


def test_the_command_exits_0_when_no_eligible_issue_remains(monkeypatch: pytest.MonkeyPatch):
    github = FakeGitHub(
        {"ready-for-agent"},
        [
            _issue(4, "needs-info", title="Draft", body="Not ready."),
            _issue(8, "bug", title="Crash", body="It crashes."),
            _issue(9, "factory:running", title="Claimed", body="In progress."),
        ],
    )
    _install(monkeypatch, github)
    result = _run(REPO)
    assert result.exit_code == 0
    assert github.events == [("labels", SLUG), ("list", SLUG)]


def test_the_command_exits_after_a_single_pass(monkeypatch: pytest.MonkeyPatch):
    github = FakeGitHub(
        {"ready-for-agent", "bug", "factory:running"},
        [
            _issue(4, "needs-info"),
            _issue(8, "bug"),
            _issue(9, "ready-for-agent", "factory:running"),
        ],
    )
    _install(monkeypatch, github)
    result = _run(REPO)
    assert result.exit_code == 0
    assert github.events.count(("labels", SLUG)) == 1
    assert github.events.count(("list", SLUG)) == 1
    assert [event for event in github.events if event[0] not in {"labels", "list"}] == []


def test_an_eligible_issue_is_left_untouched(monkeypatch: pytest.MonkeyPatch):
    github = FakeGitHub(
        {"ready-for-agent"},
        [_issue(3, "ready-for-agent", title="Add a command", body="Ship the change.")],
    )
    _install(monkeypatch, github)

    def refuse_factory(*_args, **_kwargs):
        raise AssertionError("factory started")

    monkeypatch.setattr("software_factory.cli.main.WorkflowRunner", refuse_factory)
    result = _run(REPO)
    assert result.exit_code == 0, result.stdout + result.stderr
    assert github.events == [("labels", SLUG), ("list", SLUG)]
    assert "Task ID" not in result.stdout
