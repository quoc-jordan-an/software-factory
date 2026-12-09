"""factory issues selects a GitHub repository and takes ready issues."""

from __future__ import annotations

import json
from dataclasses import dataclass
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from software_factory.cli.main import app
from software_factory.issues import GhIssueTracker, IssueCommandError

runner = CliRunner()
REPO = "https://github.com/quoc-jordan-an/test-repo-for-factory"
SLUG = "quoc-jordan-an/test-repo-for-factory"


@dataclass(frozen=True)
class _Issue:
    number: int
    title: str
    body: str
    labels: tuple[str, ...]
    created_at: str = ""
    assignees: tuple[str, ...] = ()


def _issue(
    number: int,
    *labels: str,
    title: str = "Title",
    body: str = "Body",
    created_at: str = "",
    assignees: tuple[str, ...] = (),
) -> _Issue:
    return _Issue(number, title, body, labels, created_at, assignees)


class FakeGitHub:
    """Records the GitHub operations a command asks for."""

    def __init__(
        self,
        labels: set[str] | None = None,
        issues: list | None = None,
        *,
        fail_comment: bool = False,
        fail_close: bool = False,
    ) -> None:
        self.labels = set(labels or ())
        self.issues = list(issues or [])
        self.fail_comment = fail_comment
        self.fail_close = fail_close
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
        if self.fail_comment:
            raise IssueCommandError("comment failed")

    def close(self, repo: str, number: int) -> None:
        self.events.append(("close", repo, number))
        if self.fail_close:
            raise IssueCommandError("close failed")


def _install(monkeypatch: pytest.MonkeyPatch, github: FakeGitHub) -> None:
    monkeypatch.setattr("software_factory.cli.main.GhIssueTracker", lambda: github)


def _run(repo: str):
    return runner.invoke(app, ["issues", "--repo", repo])


def _stub_factory(
    monkeypatch: pytest.MonkeyPatch,
    github: FakeGitHub,
    task_ids: list[str],
    exit_codes: list[int] | None = None,
) -> list[tuple]:
    """Replace the factory start with a stub that returns a task id and an exit code."""

    started: list[tuple] = []
    remaining = list(task_ids)
    codes = list(exit_codes) if exit_codes is not None else [0] * len(task_ids)

    def start(repo: str, task: str, task_id: str = ""):
        claim = tuple(event for event in github.events if event[0] in {"add", "remove"})
        started.append((repo, task, claim))
        return SimpleNamespace(task_id=remaining.pop(0), exit_code=codes.pop(0))

    monkeypatch.setattr("software_factory.cli.main._start_queued_task", start, raising=False)
    return started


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


def test_an_assigned_issue_labeled_ready_for_agent_is_taken(monkeypatch: pytest.MonkeyPatch):
    github = FakeGitHub(
        {"ready-for-agent"},
        [
            _issue(
                12,
                "ready-for-agent",
                title="Add a command",
                body="Ship the change.",
                assignees=("ada",),
            )
        ],
    )
    _install(monkeypatch, github)
    started = _stub_factory(monkeypatch, github, ["task-assigned"])
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    result = _run(REPO)
    assert result.exit_code == 0, result.stdout + result.stderr
    assert started == [
        (
            REPO,
            "Add a command\n\nShip the change.",
            (
                ("add", SLUG, 12, "factory:running"),
                ("remove", SLUG, 12, "ready-for-agent"),
            ),
        )
    ]


def test_factory_running_is_created_when_missing_then_added_before_ready_is_removed(
    monkeypatch: pytest.MonkeyPatch,
):
    github = FakeGitHub(
        {"ready-for-agent"},
        [_issue(6, "ready-for-agent", title="Claim me", body="Please.")],
    )
    _install(monkeypatch, github)
    _stub_factory(monkeypatch, github, ["task-claim"])
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    result = _run(REPO)
    assert result.exit_code == 0, result.stdout + result.stderr
    claim = [event for event in github.events if event[0] in {"create", "add", "remove"}]
    assert claim == [
        ("create", SLUG, "factory:running"),
        ("add", SLUG, 6, "factory:running"),
        ("remove", SLUG, 6, "ready-for-agent"),
    ]


def test_factory_running_is_not_created_when_the_repository_already_has_it(
    monkeypatch: pytest.MonkeyPatch,
):
    github = FakeGitHub(
        {"ready-for-agent", "factory:running"},
        [_issue(6, "ready-for-agent", title="Claim me", body="Please.")],
    )
    _install(monkeypatch, github)
    _stub_factory(monkeypatch, github, ["task-claim"])
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    result = _run(REPO)
    assert result.exit_code == 0, result.stdout + result.stderr
    assert ("create", SLUG, "factory:running") not in github.events
    assert ("add", SLUG, 6, "factory:running") in github.events
    assert ("remove", SLUG, 6, "ready-for-agent") in github.events


def test_provider_checks_run_after_an_eligible_issue_is_known_and_before_the_claim(
    monkeypatch: pytest.MonkeyPatch,
):
    github = FakeGitHub(
        {"ready-for-agent"},
        [_issue(6, "ready-for-agent", title="Claim me", body="Please.")],
    )
    _install(monkeypatch, github)
    started = _stub_factory(monkeypatch, github, ["task-claim"])
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    result = _run(REPO)
    assert result.exit_code == 1
    assert "Provider configuration is not usable" in result.stderr
    assert github.events == [("labels", SLUG), ("list", SLUG)]
    assert started == []


def test_a_pass_with_no_eligible_issue_does_not_check_providers(monkeypatch: pytest.MonkeyPatch):
    github = FakeGitHub(
        {"ready-for-agent"},
        [_issue(4, "needs-info", title="Draft", body="Not ready.")],
    )
    _install(monkeypatch, github)
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    result = _run(REPO)
    assert result.exit_code == 0, result.stdout + result.stderr
    assert "Provider configuration" not in result.stderr
    assert github.events == [("labels", SLUG), ("list", SLUG)]


def test_a_completed_run_comments_with_the_task_id_branch_and_completed_words(
    monkeypatch: pytest.MonkeyPatch,
):
    github = FakeGitHub(
        {"ready-for-agent", "factory:running"},
        [_issue(12, "ready-for-agent", title="Add a command", body="Ship the change.")],
    )
    _install(monkeypatch, github)
    _stub_factory(monkeypatch, github, ["task-assigned"])
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    result = _run(REPO)
    assert result.exit_code == 0, result.stdout + result.stderr
    assert (
        "comment",
        SLUG,
        12,
        "The run completed.\nTask id: task-assigned\nBranch: factory/task-assigned",
    ) in github.events


def test_the_issue_is_closed_only_after_the_completed_comment(monkeypatch: pytest.MonkeyPatch):
    github = FakeGitHub(
        {"ready-for-agent", "factory:running"},
        [_issue(12, "ready-for-agent", title="Add a command", body="Ship the change.")],
    )
    _install(monkeypatch, github)
    _stub_factory(monkeypatch, github, ["task-assigned"])
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    result = _run(REPO)
    assert result.exit_code == 0, result.stdout + result.stderr
    comment = (
        "comment",
        SLUG,
        12,
        "The run completed.\nTask id: task-assigned\nBranch: factory/task-assigned",
    )
    close = ("close", SLUG, 12)
    assert comment in github.events
    assert close in github.events
    assert github.events.index(comment) < github.events.index(close)


def test_a_ready_bug_is_taken_before_an_older_ready_issue_that_is_not_a_bug(
    monkeypatch: pytest.MonkeyPatch,
):
    github = FakeGitHub(
        {"ready-for-agent", "bug", "factory:running"},
        [
            _issue(
                2,
                "ready-for-agent",
                title="Older feature",
                body="Feature body.",
                created_at="2019-01-01T00:00:00Z",
            ),
            _issue(
                4,
                "ready-for-agent",
                "bug",
                title="Newer bug",
                body="New bug.",
                created_at="2021-01-01T00:00:00Z",
            ),
        ],
    )
    _install(monkeypatch, github)
    started = _stub_factory(monkeypatch, github, ["task-bug", "task-feature"])
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    result = _run(REPO)
    assert result.exit_code == 0, result.stdout + result.stderr
    assert [event for event in github.events if event[0] == "add"] == [
        ("add", SLUG, 4, "factory:running"),
        ("add", SLUG, 2, "factory:running"),
    ]
    assert [item[1] for item in started] == [
        "Newer bug\n\nNew bug.",
        "Older feature\n\nFeature body.",
    ]


def test_the_older_bug_is_taken_before_a_newer_bug(monkeypatch: pytest.MonkeyPatch):
    github = FakeGitHub(
        {"ready-for-agent", "bug", "factory:running"},
        [
            _issue(
                4,
                "ready-for-agent",
                "bug",
                title="Newer bug",
                body="New bug.",
                created_at="2021-01-01T00:00:00Z",
            ),
            _issue(
                3,
                "ready-for-agent",
                "bug",
                title="Older bug",
                body="Old bug.",
                created_at="2020-01-01T00:00:00Z",
            ),
        ],
    )
    _install(monkeypatch, github)
    started = _stub_factory(monkeypatch, github, ["task-old", "task-new"])
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    result = _run(REPO)
    assert result.exit_code == 0, result.stdout + result.stderr
    assert [event for event in github.events if event[0] == "add"] == [
        ("add", SLUG, 3, "factory:running"),
        ("add", SLUG, 4, "factory:running"),
    ]
    assert [item[1] for item in started] == [
        "Older bug\n\nOld bug.",
        "Newer bug\n\nNew bug.",
    ]


def test_the_older_non_bug_is_taken_before_a_newer_non_bug_after_the_bugs(
    monkeypatch: pytest.MonkeyPatch,
):
    github = FakeGitHub(
        {"ready-for-agent", "bug", "factory:running"},
        [
            _issue(
                2,
                "ready-for-agent",
                title="Newer feature",
                body="New feature.",
                created_at="2022-01-01T00:00:00Z",
            ),
            _issue(
                3,
                "ready-for-agent",
                "bug",
                title="Older bug",
                body="Old bug.",
                created_at="2020-01-01T00:00:00Z",
            ),
            _issue(
                4,
                "ready-for-agent",
                "bug",
                title="Newer bug",
                body="New bug.",
                created_at="2021-01-01T00:00:00Z",
            ),
            _issue(
                1,
                "ready-for-agent",
                title="Older feature",
                body="Old feature.",
                created_at="2019-01-01T00:00:00Z",
            ),
        ],
    )
    _install(monkeypatch, github)
    started = _stub_factory(monkeypatch, github, ["task-old-bug", "task-new-bug", "task-old", "task-new"])
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    result = _run(REPO)
    assert result.exit_code == 0, result.stdout + result.stderr
    assert [event for event in github.events if event[0] == "add"] == [
        ("add", SLUG, 3, "factory:running"),
        ("add", SLUG, 4, "factory:running"),
        ("add", SLUG, 1, "factory:running"),
        ("add", SLUG, 2, "factory:running"),
    ]
    assert [item[1] for item in started] == [
        "Older bug\n\nOld bug.",
        "Newer bug\n\nNew bug.",
        "Older feature\n\nOld feature.",
        "Newer feature\n\nNew feature.",
    ]


def test_the_next_issue_starts_when_the_previous_run_exits_0(monkeypatch: pytest.MonkeyPatch):
    github = FakeGitHub(
        {"ready-for-agent", "factory:running"},
        [
            _issue(
                1,
                "ready-for-agent",
                title="First",
                body="Do the first.",
                created_at="2020-01-01T00:00:00Z",
            ),
            _issue(
                2,
                "ready-for-agent",
                title="Second",
                body="Do the second.",
                created_at="2021-01-01T00:00:00Z",
            ),
        ],
    )
    _install(monkeypatch, github)
    started = _stub_factory(monkeypatch, github, ["task-first", "task-second"])
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    result = _run(REPO)
    assert result.exit_code == 0, result.stdout + result.stderr
    assert [item[1] for item in started] == [
        "First\n\nDo the first.",
        "Second\n\nDo the second.",
    ]
    assert github.events.index(("close", SLUG, 1)) < github.events.index(
        ("add", SLUG, 2, "factory:running")
    )
    assert (
        "comment",
        SLUG,
        2,
        "The run completed.\nTask id: task-second\nBranch: factory/task-second",
    ) in github.events
    assert ("close", SLUG, 2) in github.events


def test_a_failed_run_comments_that_the_run_failed_and_leaves_the_issue_open(
    monkeypatch: pytest.MonkeyPatch,
):
    github = FakeGitHub(
        {"ready-for-agent", "factory:running"},
        [
            _issue(
                1,
                "ready-for-agent",
                title="First",
                body="Do the first.",
                created_at="2020-01-01T00:00:00Z",
            ),
            _issue(
                2,
                "ready-for-agent",
                title="Second",
                body="Do the second.",
                created_at="2021-01-01T00:00:00Z",
            ),
        ],
    )
    _install(monkeypatch, github)
    started = _stub_factory(monkeypatch, github, ["task-fail", "task-next"], [1, 0])
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    result = _run(REPO)
    assert result.exit_code == 1, result.stdout + result.stderr
    assert (
        "comment",
        SLUG,
        1,
        "The run failed.\nTask id: task-fail\nBranch: factory/task-fail",
    ) in github.events
    assert not any(event[0] == "close" for event in github.events)
    assert [item[1] for item in started] == ["First\n\nDo the first."]
    assert ("add", SLUG, 2, "factory:running") not in github.events


def test_a_run_waiting_for_approval_comments_and_leaves_the_issue_open(
    monkeypatch: pytest.MonkeyPatch,
):
    github = FakeGitHub(
        {"ready-for-agent", "factory:running"},
        [
            _issue(
                8,
                "ready-for-agent",
                title="Wait",
                body="Needs a person.",
                created_at="2020-01-01T00:00:00Z",
            ),
            _issue(
                9,
                "ready-for-agent",
                title="Later",
                body="Do this after.",
                created_at="2021-01-01T00:00:00Z",
            ),
        ],
    )
    _install(monkeypatch, github)
    started = _stub_factory(monkeypatch, github, ["task-wait", "task-next"], [2, 0])
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    result = _run(REPO)
    assert result.exit_code == 2, result.stdout + result.stderr
    assert (
        "comment",
        SLUG,
        8,
        "The run is waiting for `factory approve task-wait`.\nTask id: task-wait\nBranch: factory/task-wait",
    ) in github.events
    assert not any(event[0] == "close" for event in github.events)
    assert [item[1] for item in started] == ["Wait\n\nNeeds a person."]
    assert ("add", SLUG, 9, "factory:running") not in github.events


def test_a_failed_comment_stops_the_pass_without_closing_the_issue(
    monkeypatch: pytest.MonkeyPatch,
):
    github = FakeGitHub(
        {"ready-for-agent", "factory:running"},
        [
            _issue(
                1,
                "ready-for-agent",
                title="First",
                body="Do the first.",
                created_at="2020-01-01T00:00:00Z",
            ),
            _issue(
                2,
                "ready-for-agent",
                title="Second",
                body="Do the second.",
                created_at="2021-01-01T00:00:00Z",
            ),
        ],
        fail_comment=True,
    )
    _install(monkeypatch, github)
    started = _stub_factory(monkeypatch, github, ["task-ok", "task-next"], [0, 0])
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    result = _run(REPO)
    assert result.exit_code == 1, result.stdout + result.stderr
    assert (
        "comment",
        SLUG,
        1,
        "The run completed.\nTask id: task-ok\nBranch: factory/task-ok",
    ) in github.events
    assert not any(event[0] == "close" for event in github.events)
    assert [item[1] for item in started] == ["First\n\nDo the first."]
    assert ("add", SLUG, 2, "factory:running") not in github.events


def test_a_failed_close_after_a_completed_comment_stops_the_pass(
    monkeypatch: pytest.MonkeyPatch,
):
    github = FakeGitHub(
        {"ready-for-agent", "factory:running"},
        [
            _issue(
                1,
                "ready-for-agent",
                title="First",
                body="Do the first.",
                created_at="2020-01-01T00:00:00Z",
            ),
            _issue(
                2,
                "ready-for-agent",
                title="Second",
                body="Do the second.",
                created_at="2021-01-01T00:00:00Z",
            ),
        ],
        fail_close=True,
    )
    _install(monkeypatch, github)
    started = _stub_factory(monkeypatch, github, ["task-ok", "task-next"], [0, 0])
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    result = _run(REPO)
    assert result.exit_code == 1, result.stdout + result.stderr
    assert (
        "comment",
        SLUG,
        1,
        "The run completed.\nTask id: task-ok\nBranch: factory/task-ok",
    ) in github.events
    assert ("close", SLUG, 1) in github.events
    assert github.events.index(
        ("comment", SLUG, 1, "The run completed.\nTask id: task-ok\nBranch: factory/task-ok")
    ) < github.events.index(("close", SLUG, 1))
    assert [item[1] for item in started] == ["First\n\nDo the first."]
    assert ("add", SLUG, 2, "factory:running") not in github.events


def test_a_later_pass_leaves_a_claimed_issue_alone_until_it_is_ready_again(
    monkeypatch: pytest.MonkeyPatch,
):
    github = FakeGitHub(
        {"ready-for-agent", "factory:running"},
        [_issue(9, "factory:running", title="Claimed", body="In progress.")],
    )
    _install(monkeypatch, github)
    started = _stub_factory(monkeypatch, github, ["task-should-not-run"])
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    result = _run(REPO)
    assert result.exit_code == 0, result.stdout + result.stderr
    assert started == []
    assert github.events == [("labels", SLUG), ("list", SLUG)]


def test_an_issue_with_a_title_and_an_empty_body_is_eligible(monkeypatch: pytest.MonkeyPatch):
    github = FakeGitHub(
        {"ready-for-agent"},
        [_issue(4, "ready-for-agent", title="  Fix the heading  ", body="")],
    )
    _install(monkeypatch, github)
    started = _stub_factory(monkeypatch, github, ["task-empty"])
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    result = _run(REPO)
    assert result.exit_code == 0, result.stdout + result.stderr
    assert started == [
        (
            REPO,
            "  Fix the heading  ",
            (
                ("add", SLUG, 4, "factory:running"),
                ("remove", SLUG, 4, "ready-for-agent"),
            ),
        )
    ]


def test_the_task_text_keeps_the_title_and_body_as_github_returned_them(
    monkeypatch: pytest.MonkeyPatch,
):
    github = FakeGitHub(
        {"ready-for-agent", "factory:running"},
        [
            _issue(
                4,
                "ready-for-agent",
                title="  Keep the title  ",
                body="  Body as written.\n",
            )
        ],
    )
    _install(monkeypatch, github)
    started = _stub_factory(monkeypatch, github, ["task-words"])
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    result = _run(REPO)
    assert result.exit_code == 0, result.stdout + result.stderr
    assert started == [
        (
            REPO,
            "  Keep the title  \n\n  Body as written.\n",
            (
                ("add", SLUG, 4, "factory:running"),
                ("remove", SLUG, 4, "ready-for-agent"),
            ),
        )
    ]


def test_a_ready_label_and_issue_past_the_first_200_are_still_read(monkeypatch: pytest.MonkeyPatch):
    """The tracker reads every GitHub page, so item 201 is not dropped."""

    labels = [{"name": f"label-{index}"} for index in range(200)]
    labels.append({"name": "ready-for-agent"})
    issues = [
        {
            "number": number,
            "title": f"Issue {number}",
            "body": "Body",
            "labels": [{"name": "bug"}],
            "created_at": "2020-01-01T00:00:00Z",
            "createdAt": "2020-01-01T00:00:00Z",
        }
        for number in range(1, 201)
    ]
    issues.append(
        {
            "number": 201,
            "title": "Past the page",
            "body": "Still ready.",
            "labels": [{"name": "ready-for-agent"}],
            "created_at": "2021-06-01T00:00:00Z",
            "createdAt": "2021-06-01T00:00:00Z",
        }
    )

    def fake_run(argv, **kwargs):
        args = list(argv)
        limit = 200
        if "--limit" in args:
            limit = int(args[args.index("--limit") + 1])
        if "label" in args and "list" in args:
            payload = labels[:limit]
        elif "issue" in args and "list" in args:
            payload = issues[:limit]
        elif "--paginate" in args:
            endpoint = next(arg for arg in args if arg.startswith("repos/"))
            payload = labels if endpoint.rsplit("?", 1)[0].endswith("/labels") else issues
        elif any(arg.startswith("repos/") and "page=" in arg for arg in args):
            endpoint = next(arg for arg in args if arg.startswith("repos/"))
            query = endpoint.split("?", 1)[1]
            page = 1
            per_page = 100
            for part in query.split("&"):
                if part.startswith("page="):
                    page = int(part.split("=", 1)[1])
                elif part.startswith("per_page="):
                    per_page = int(part.split("=", 1)[1])
            source = labels if "/labels" in endpoint else issues
            start = (page - 1) * per_page
            payload = source[start : start + per_page]
        else:
            return SimpleNamespace(returncode=1, stdout="", stderr="unexpected gh command")
        return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")

    monkeypatch.setattr("software_factory.issues.subprocess.run", fake_run)
    tracker = GhIssueTracker()
    assert "ready-for-agent" in tracker.list_labels("acme/widget")
    listed = tracker.list_issues("acme/widget")
    assert [issue.number for issue in listed] == list(range(1, 202))
    assert listed[-1].title == "Past the page"
    assert listed[-1].body == "Still ready."
    assert listed[-1].labels == ("ready-for-agent",)


def test_a_raised_start_comments_the_failure_and_stops_the_pass(monkeypatch: pytest.MonkeyPatch):
    github = FakeGitHub(
        {"ready-for-agent", "factory:running"},
        [
            _issue(
                1,
                "ready-for-agent",
                title="First",
                body="Do the first.",
                created_at="2020-01-01T00:00:00Z",
            ),
            _issue(
                2,
                "ready-for-agent",
                title="Second",
                body="Do the second.",
                created_at="2021-01-01T00:00:00Z",
            ),
        ],
    )
    _install(monkeypatch, github)

    def start(repo: str, task: str, task_id: str = ""):
        raise RuntimeError("runner exploded")

    monkeypatch.setattr("software_factory.cli.main._start_queued_task", start, raising=False)
    monkeypatch.setattr(
        "software_factory.issues.new_task_id",
        lambda: "task-from-queue",
        raising=False,
    )
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    result = _run(REPO)
    assert result.exit_code == 1, result.stdout + result.stderr
    assert (
        "comment",
        SLUG,
        1,
        "The run failed.\nTask id: task-from-queue\nBranch: factory/task-from-queue",
    ) in github.events
    assert not any(event[0] == "close" for event in github.events)
    assert ("add", SLUG, 2, "factory:running") not in github.events


def test_a_missing_task_id_still_names_the_branch_the_queue_would_have_used(
    monkeypatch: pytest.MonkeyPatch,
):
    github = FakeGitHub(
        {"ready-for-agent", "factory:running"},
        [_issue(1, "ready-for-agent", title="First", body="Do the first.")],
    )
    _install(monkeypatch, github)

    def start(repo: str, task: str, task_id: str = ""):
        return SimpleNamespace(task_id="", exit_code=1)

    monkeypatch.setattr("software_factory.cli.main._start_queued_task", start, raising=False)
    monkeypatch.setattr(
        "software_factory.issues.new_task_id",
        lambda: "task-from-queue",
        raising=False,
    )
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    result = _run(REPO)
    assert result.exit_code == 1, result.stdout + result.stderr
    assert (
        "comment",
        SLUG,
        1,
        "The run failed.\nTask id: task-from-queue\nBranch: factory/task-from-queue",
    ) in github.events
    assert not any(event[0] == "close" for event in github.events)


def test_keyboard_interrupt_during_start_is_not_a_failed_comment(monkeypatch: pytest.MonkeyPatch):
    github = FakeGitHub(
        {"ready-for-agent", "factory:running"},
        [_issue(1, "ready-for-agent", title="First", body="Do the first.")],
    )
    _install(monkeypatch, github)

    def start(repo: str, task: str, task_id: str = ""):
        raise KeyboardInterrupt()

    monkeypatch.setattr("software_factory.cli.main._start_queued_task", start, raising=False)
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    result = _run(REPO)
    assert result.exit_code == 130
    assert not any(event[0] == "comment" for event in github.events)


def test_system_exit_during_start_is_not_a_failed_comment(monkeypatch: pytest.MonkeyPatch):
    github = FakeGitHub(
        {"ready-for-agent", "factory:running"},
        [_issue(1, "ready-for-agent", title="First", body="Do the first.")],
    )
    _install(monkeypatch, github)

    def start(repo: str, task: str, task_id: str = ""):
        raise SystemExit(3)

    monkeypatch.setattr("software_factory.cli.main._start_queued_task", start, raising=False)
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    result = _run(REPO)
    assert result.exit_code == 3
    assert isinstance(result.exception, SystemExit)
    assert not any(event[0] == "comment" for event in github.events)
