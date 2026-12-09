"""Git operations that refuse protected branches and force pushes."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from software_factory.exceptions import PermissionDenied, WorkspaceError
from software_factory.logging_utils import redact


class GitWorkspace:
    def __init__(self, path: Path, protected_branches: list[str] | None = None) -> None:
        self.path = Path(path)
        self.protected = set(protected_branches or [])

    def run(self, args: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
        for arg in args:
            if arg in {"--force", "--force-with-lease"} or (arg.startswith("+") and ":" in arg):
                raise PermissionDenied("force-updating git refs is not allowed")
        process = subprocess.run(
            ["git", *args],
            cwd=self.path,
            capture_output=True,
            text=True,
            check=False,
        )
        if check and process.returncode != 0:
            detail = redact((process.stderr or process.stdout or "git failed").strip())
            raise WorkspaceError(detail)
        return process

    def current_branch(self) -> str:
        return self.run(["rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()

    def is_protected(self, branch: str) -> bool:
        if branch.lower() in {"main", "master"}:
            return True
        return branch in self.protected

    def checkout_new(self, branch: str) -> None:
        if self.is_protected(branch) or branch.startswith("-"):
            raise PermissionDenied(f"refusing to create protected or invalid branch '{branch}'")
        process = self.run(["checkout", "-b", branch], check=False)
        if process.returncode != 0:
            raise WorkspaceError(redact((process.stderr or process.stdout or "could not create branch").strip()))

    def status(self) -> str:
        return self.run(["status", "--porcelain"]).stdout

    def diff_head(self) -> str:
        return self.run(["diff", "--no-ext-diff", "HEAD"]).stdout

    def untracked(self) -> list[str]:
        output = self.run(["ls-files", "--others", "--exclude-standard"]).stdout
        return [line for line in output.splitlines() if line]

    def changed_files(self) -> list[str]:
        files: list[str] = []
        for line in self.status().splitlines():
            if len(line) < 4:
                continue
            path = line[3:]
            if " -> " in path:
                path = path.split(" -> ", 1)[1]
            files.append(path.strip().strip('"'))
        return files

    def files_changed_since(self, base: str) -> list[str]:
        process = self.run(["diff", "--name-only", f"{base}...HEAD"], check=False)
        if process.returncode != 0:
            return self.changed_files()
        return [line for line in process.stdout.splitlines() if line]

    def commits_ahead(self, base: str) -> int:
        process = self.run(["rev-list", "--count", f"{base}..HEAD"], check=False)
        if process.returncode != 0:
            return 0
        try:
            return int(process.stdout.strip() or "0")
        except ValueError:
            return 0

    def commit_all(self, message: str) -> str | None:
        branch = self.current_branch()
        if self.is_protected(branch):
            raise PermissionDenied(f"refusing to commit on protected branch '{branch}'")
        self.run(["add", "-A"])
        self._unstage_caches()
        process = self.run(
            [
                "-c",
                "user.email=software-factory@localhost",
                "-c",
                "user.name=Software Factory",
                "commit",
                "-m",
                message,
            ],
            check=False,
        )
        combined = f"{process.stdout}\n{process.stderr}".lower()
        if process.returncode != 0:
            if "nothing to commit" in combined or "no changes added to commit" in combined:
                return None
            raise WorkspaceError(redact((process.stderr or process.stdout or "git commit failed").strip()))
        return self.run(["rev-parse", "HEAD"]).stdout.strip()

    def _unstage_caches(self) -> None:
        staged = self.run(["diff", "--cached", "--name-only"], check=False).stdout.splitlines()
        junk = [path for path in staged if _is_generated_cache(path)]
        if junk:
            self.run(["reset", "-q", "--", *junk])

    def push(self, remote: str, branch: str) -> subprocess.CompletedProcess[str]:
        if self.is_protected(branch):
            raise PermissionDenied(f"refusing to push protected branch '{branch}'")
        if self.current_branch() != branch:
            raise PermissionDenied("refusing to push because the task branch is not checked out")
        if not remote or remote.startswith("-"):
            raise PermissionDenied("invalid git remote")
        # The refspec is a fast-forward update of the task branch only.
        return self.run(["push", "-u", remote, f"{branch}:{branch}"], check=False)

    def origin_url(self) -> str:
        process = self.run(["remote", "get-url", "origin"], check=False)
        if process.returncode != 0:
            return ""
        return process.stdout.strip()

    def use_github_ssh_origin(self) -> str:
        """Point a GitHub origin at git@github.com so push can use SSH keys."""

        current = self.origin_url()
        ssh_url = github_ssh_url(current)
        if ssh_url and ssh_url != current:
            self.run(["remote", "set-url", "origin", ssh_url])
        return self.origin_url()

    def default_branch(self) -> str:
        process = self.run(["symbolic-ref", "--short", "refs/remotes/origin/HEAD"], check=False)
        if process.returncode == 0:
            name = process.stdout.strip()
            if name.startswith("origin/"):
                return name.split("/", 1)[1]
        current = self.current_branch()
        if current != "HEAD":
            return current
        for candidate in ("main", "master"):
            if self.run(["rev-parse", "--verify", "--quiet", candidate], check=False).returncode == 0:
                return candidate
        raise WorkspaceError("the repository has no default branch to update")

    def update_default_branch(self) -> str:
        """Fast-forward the default branch from origin and check it out."""

        if self.status().strip():
            raise WorkspaceError("refusing to update a checkout that has uncommitted changes")
        branch = self.default_branch()
        remote = self.origin_url()
        if remote:
            fetched = self.run(["fetch", "origin", branch], check=False)
            if fetched.returncode != 0:
                detail = redact((fetched.stderr or fetched.stdout or "git fetch failed").strip())
                raise WorkspaceError(detail)
        self.run(["checkout", branch])
        if remote:
            merged = self.run(["merge", "--ff-only", f"origin/{branch}"], check=False)
            if merged.returncode != 0:
                detail = redact((merged.stderr or merged.stdout or "could not fast-forward the default branch").strip())
                raise WorkspaceError(detail)
        return branch


def _is_generated_cache(path: str) -> bool:
    parts = path.split("/")
    return "__pycache__" in parts or ".pytest_cache" in parts or path.endswith(".pyc")


def is_local_remote(url: str) -> bool:
    return not url or url.startswith("/") or url.startswith("file:") or url.startswith(".") or url.startswith("~")


_GITHUB_HTTPS = re.compile(r"https://github\.com/([^/\s]+)/([^/\s]+?)(?:\.git)?/?$")
_GITHUB_SSH = re.compile(r"git@github\.com:([^/\s]+)/([^/\s]+?)(?:\.git)?$")
_GITHUB_SSH_SCHEME = re.compile(r"ssh://git@github\.com/([^/\s]+)/([^/\s]+?)(?:\.git)?/?$")


def github_ssh_url(url: str) -> str | None:
    """Return git@github.com:owner/repo.git for a GitHub remote, or None."""

    text = (url or "").strip()
    for pattern in (_GITHUB_HTTPS, _GITHUB_SSH, _GITHUB_SSH_SCHEME):
        match = pattern.fullmatch(text)
        if match:
            return f"git@github.com:{match.group(1)}/{match.group(2)}.git"
    return None
