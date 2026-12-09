"""Git and test actions invoked by the workflow, not by agents."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from software_factory.logging_utils import redact
from software_factory.repository.git import GitWorkspace, is_local_remote
from software_factory.security.sandbox import scrub_env
from software_factory.tools.base import ToolResult
from software_factory.util import clip


def looks_environmental(result: ToolResult) -> bool:
    if result.exit_code == 127:
        return True
    text = f"{result.output}\n{result.error or ''}".lower()
    needles = (
        "command not found",
        "no module named pytest",
        "modulenotfounderror: no module named pytest",
        ": not found",
    )
    return any(needle in text for needle in needles)


def diff_packet(git: GitWorkspace, limit: int) -> str:
    parts = ["## status", git.status() or "(clean)", "## diff", git.diff_head() or "(empty)"]
    for relative in git.untracked()[:30]:
        path = git.path / relative
        if not path.is_file() or path.stat().st_size > 100_000:
            parts.append(f"## untracked {relative}\n(skipped)")
            continue
        try:
            content = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            content = "(unreadable)"
        parts.append(f"## untracked {relative}\n{clip(content, 4_000)}")
    return clip("\n".join(parts), limit)


def commit_message(state: dict) -> str:
    plan = state.get("plan") or {}
    summary = (plan.get("task_summary") or state.get("task") or "factory task").strip().splitlines()[0]
    summary = summary[:120]
    return f"factory: {summary}\n\nTask-Id: {state.get('task_id')}\n"


def push_branch(git: GitWorkspace, remote: str, branch: str) -> dict:
    git.use_github_ssh_origin()
    url = git.origin_url()
    if is_local_remote(url):
        return {
            "pushed": False,
            "attempted": False,
            "reason": "origin is missing or points at a local path; refusing to modify the source repository",
        }
    process = git.push(remote, branch)
    if process.returncode != 0:
        return {
            "pushed": False,
            "attempted": True,
            "reason": redact((process.stderr or process.stdout or "git push failed").strip()),
        }
    return {"pushed": True, "attempted": True, "remote": remote, "branch": branch}


def create_pull_request(repo: Path, task_dir: Path, branch: str, base: str, title: str, body: str) -> dict:
    draft = task_dir / "pull_request.md"
    draft.write_text(f"# {title}\n\n{body}\n", encoding="utf-8")
    if is_local_remote(GitWorkspace(repo).origin_url()):
        return {
            "created": False,
            "draft_path": str(draft),
            "reason": "origin is a local path, so no pull request was opened",
        }
    gh = shutil.which("gh")
    if gh is None:
        return {
            "created": False,
            "draft_path": str(draft),
            "reason": "GitHub CLI (gh) is not installed",
        }
    process = subprocess.run(
        [gh, "pr", "create", "--title", title, "--body", body, "--head", branch, "--base", base],
        cwd=repo,
        env=scrub_env(allow={"GH_TOKEN", "GITHUB_TOKEN", "SSH_AUTH_SOCK", "SSH_AGENT_PID"}),
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if process.returncode != 0:
        return {
            "created": False,
            "draft_path": str(draft),
            "reason": redact((process.stderr or process.stdout or "gh pr create failed")[-500:]),
        }
    return {"created": True, "url": process.stdout.strip(), "draft_path": str(draft)}


def merge_pull_request(repo: Path, task_branch: str, protected: list[str]) -> dict:
    """Merge through `gh` only. Never push or commit on a protected branch."""

    git = GitWorkspace(repo, protected)
    if git.is_protected(git.current_branch()):
        return {"merged": False, "reason": "refusing to merge while a protected branch is checked out"}
    gh = shutil.which("gh")
    if gh is None:
        return {
            "merged": False,
            "reason": "GitHub CLI (gh) is not installed. Refusing to merge locally into a protected branch.",
        }
    process = subprocess.run(
        [gh, "pr", "merge", "--merge"],
        cwd=repo,
        env=scrub_env(allow={"GH_TOKEN", "GITHUB_TOKEN", "SSH_AUTH_SOCK", "SSH_AGENT_PID"}),
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if git.current_branch() != task_branch and git.is_protected(git.current_branch()):
        git.run(["checkout", task_branch], check=False)
    if process.returncode != 0:
        return {
            "merged": False,
            "reason": redact((process.stderr or process.stdout or "gh pr merge failed")[-500:]),
        }
    return {"merged": True, "reason": "pull request merged through gh"}
