"""One pass over the open issues on a GitHub target repository."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass

from software_factory.exceptions import SoftwareFactoryError
from software_factory.repository.git import github_ssh_url

READY_LABEL = "ready-for-agent"


class IssueCommandError(SoftwareFactoryError):
    """GitHub could not be listed."""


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


class GhIssueTracker:
    """Issue labels and open issues through the GitHub CLI."""

    def list_labels(self, repo: str) -> set[str]:
        payload = _loads(self._gh(["label", "list", "--repo", repo, "--limit", "200", "--json", "name"]))
        return {str(item["name"]) for item in payload if isinstance(item, dict) and item.get("name")}

    def list_issues(self, repo: str) -> list[RemoteIssue]:
        payload = _loads(
            self._gh(
                [
                    "issue",
                    "list",
                    "--repo",
                    repo,
                    "--state",
                    "open",
                    "--limit",
                    "200",
                    "--json",
                    "number,title,body,labels,createdAt",
                ]
            )
        )
        issues: list[RemoteIssue] = []
        for item in payload:
            if not isinstance(item, dict) or "number" not in item:
                continue
            issues.append(
                RemoteIssue(
                    number=int(item["number"]),
                    title=str(item.get("title") or ""),
                    body=str(item.get("body") or ""),
                    labels=_label_names(item.get("labels")),
                    created_at=str(item.get("createdAt") or ""),
                )
            )
        return issues

    def _gh(self, args: list[str]) -> str:
        process = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
        if process.returncode != 0:
            detail = (process.stderr or process.stdout or "gh failed").strip()
            raise IssueCommandError(detail)
        return process.stdout


def run_issue_pass(repo_url: str, tracker: GhIssueTracker) -> int:
    """Read one repository once and do not label, comment, close, or start the factory."""

    slug = github_repo_slug(repo_url)
    labels = tracker.list_labels(slug)
    if READY_LABEL not in labels:
        return 0
    # One read of the open issues. This pass does not label, comment, or close.
    tracker.list_issues(slug)
    return 0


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
