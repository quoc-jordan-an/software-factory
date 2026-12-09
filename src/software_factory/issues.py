"""Claim ready issues on a GitHub target repository and start one task at a time."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass

from software_factory.exceptions import SoftwareFactoryError
from software_factory.repository.git import github_ssh_url
from software_factory.util import new_task_id

READY_LABEL = "ready-for-agent"
RUNNING_LABEL = "factory:running"
BUG_LABEL = "bug"


class IssueCommandError(SoftwareFactoryError):
    """GitHub could not be listed or updated."""


def github_repo_slug(url: str) -> str:
    """Return ``owner/repo`` for a GitHub https or SSH URL."""

    ssh_url = github_ssh_url((url or "").strip())
    if not ssh_url:
        raise ValueError("--repo must be a GitHub URL (https, ssh, or git@).")
    return ssh_url.removeprefix("git@github.com:").removesuffix(".git")


@dataclass(frozen=True)
class RemoteIssue:
    number: int
    title: str
    body: str
    labels: tuple[str, ...]
    created_at: str


@dataclass(frozen=True)
class TaskOutcome:
    task_id: str
    exit_code: int


def _task_lines(task_id: str) -> str:
    return f"Task id: {task_id}\nBranch: factory/{task_id}"


def completed_comment(task_id: str) -> str:
    """Comment left on an issue after the factory run exits 0."""

    return f"The run completed.\n{_task_lines(task_id)}"


def failed_comment(task_id: str) -> str:
    """Comment left on an issue after the factory run exits 1."""

    return f"The run failed.\n{_task_lines(task_id)}"


def waiting_comment(task_id: str) -> str:
    """Comment left on an issue after the factory run exits 2."""

    return f"The run is waiting for `factory approve {task_id}`.\n{_task_lines(task_id)}"


def task_text(issue: RemoteIssue) -> str:
    """The task words are the issue title and then the body."""

    if not issue.body:
        return issue.title
    return f"{issue.title}\n\n{issue.body}"


class GhIssueTracker:
    """Issue labels, comments, and closes through the GitHub CLI."""

    def list_labels(self, repo: str) -> set[str]:
        payload = self._pages(f"repos/{repo}/labels")
        return {str(item["name"]) for item in payload if isinstance(item, dict) and item.get("name")}

    def list_issues(self, repo: str) -> list[RemoteIssue]:
        payload = self._pages(f"repos/{repo}/issues?state=open")
        issues: list[RemoteIssue] = []
        for item in payload:
            if not isinstance(item, dict) or "number" not in item or "pull_request" in item:
                continue
            issues.append(
                RemoteIssue(
                    number=int(item["number"]),
                    title=str(item.get("title") or ""),
                    body=str(item.get("body") or ""),
                    labels=_label_names(item.get("labels")),
                    created_at=str(item.get("created_at") or item.get("createdAt") or ""),
                )
            )
        return issues

    def _pages(self, endpoint: str) -> list:
        """Read every GitHub page until the response has no further page."""

        page = 1
        collected: list = []
        separator = "&" if "?" in endpoint else "?"
        while True:
            payload = _loads(
                self._gh(
                    [
                        "api",
                        "--method",
                        "GET",
                        f"{endpoint}{separator}per_page=100&page={page}",
                    ]
                )
            )
            if not payload:
                return collected
            collected.extend(payload)
            if len(payload) < 100:
                return collected
            page += 1

    def create_label(self, repo: str, name: str) -> None:
        self._gh(
            [
                "label",
                "create",
                name,
                "--repo",
                repo,
                "--color",
                "1D76DB",
            ]
        )

    def add_label(self, repo: str, number: int, label: str) -> None:
        self._gh(["issue", "edit", str(number), "--repo", repo, "--add-label", label])

    def remove_label(self, repo: str, number: int, label: str) -> None:
        self._gh(["issue", "edit", str(number), "--repo", repo, "--remove-label", label])

    def comment(self, repo: str, number: int, body: str) -> None:
        self._gh(["issue", "comment", str(number), "--repo", repo, "--body", body])

    def close(self, repo: str, number: int) -> None:
        self._gh(["issue", "close", str(number), "--repo", repo, "--reason", "completed"])

    def _gh(self, args: list[str]) -> str:
        process = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
        if process.returncode != 0:
            detail = (process.stderr or process.stdout or "gh failed").strip()
            raise IssueCommandError(detail)
        return process.stdout


def run_issue_pass(repo_url: str, tracker: GhIssueTracker, start_task, prepare=None) -> int:
    """Claim each ready issue and start one factory task for it.

    ``prepare`` runs after an eligible issue is known and before the first claim.
    """

    slug = github_repo_slug(repo_url)
    labels = tracker.list_labels(slug)
    if READY_LABEL not in labels:
        return 0
    selected = _ready_issues(tracker.list_issues(slug))
    if not selected:
        return 0
    if prepare is not None:
        prepare()
    if RUNNING_LABEL not in labels:
        tracker.create_label(slug, RUNNING_LABEL)
    for issue in selected:
        tracker.add_label(slug, issue.number, RUNNING_LABEL)
        tracker.remove_label(slug, issue.number, READY_LABEL)
        task_id = new_task_id()
        try:
            outcome = start_task(repo_url, task_text(issue), task_id)
        except (KeyboardInterrupt, SystemExit):
            raise
        except Exception:
            tracker.comment(slug, issue.number, failed_comment(task_id))
            return 1
        reported = outcome.task_id or task_id
        if outcome.exit_code != 0:
            body = (
                waiting_comment(reported)
                if outcome.exit_code == 2
                else failed_comment(reported)
            )
            tracker.comment(slug, issue.number, body)
            return outcome.exit_code
        tracker.comment(slug, issue.number, completed_comment(reported))
        tracker.close(slug, issue.number)
    return 0


def _ready_issues(issues: list) -> list:
    ready = [
        issue
        for issue in issues
        if READY_LABEL in issue.labels and RUNNING_LABEL not in issue.labels
    ]
    bugs = sorted(
        (issue for issue in ready if BUG_LABEL in issue.labels),
        key=lambda issue: issue.created_at,
    )
    others = sorted(
        (issue for issue in ready if BUG_LABEL not in issue.labels),
        key=lambda issue: issue.created_at,
    )
    return bugs + others


def _label_names(items: object) -> tuple[str, ...]:
    if not isinstance(items, list):
        return ()
    names: list[str] = []
    for item in items:
        if isinstance(item, str) and item:
            names.append(item)
        elif isinstance(item, dict) and item.get("name"):
            names.append(str(item["name"]))
    return tuple(names)


def _loads(raw: str) -> list:
    text = raw.strip()
    if not text:
        return []
    payload = json.loads(text)
    if not isinstance(payload, list):
        raise IssueCommandError("GitHub returned an unexpected list.")
    return payload
